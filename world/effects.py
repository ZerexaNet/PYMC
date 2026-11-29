# ============================================================
# PyMC - status effects (minecraft.wiki "Effect")
#
# Effects live on the player connection (conn.effects: name -> Effect). The
# client is told with Update Mob Effect / Remove Mob Effect, and applies the
# movement ones (speed, slowness, jump boost, levitation, ...) itself. The
# server applies the rest:
#   haste / mining fatigue       -> breaking speed (world.mining)
#   strength / weakness          -> melee damage (+3 / -4 per level)
#   resistance                   -> damage x (1 - 0.2 per level), not for void / kill
#   fire resistance              -> no fire, lava or hot-floor damage
#   water breathing, conduit     -> air does not run out
#   slow falling / jump boost    -> no fall damage / fall damage - level
#   regeneration, poison, wither -> heal / hurt every (50 / 25 / 40 >> amplifier) ticks
#   saturation                   -> food and saturation every tick
#   instant health / damage      -> applied at once (4 / 6 x 2^amplifier)
#
# Effect ids are the 1.21.1 mob_effect registry (minecraft-data effects.json).
# ============================================================

from __future__ import annotations

from dataclasses import dataclass

EFFECT_IDS = {name: index for index, name in enumerate((
    "speed", "slowness", "haste", "mining_fatigue", "strength", "instant_health",
    "instant_damage", "jump_boost", "nausea", "regeneration", "resistance",
    "fire_resistance", "water_breathing", "invisibility", "blindness", "night_vision",
    "hunger", "weakness", "poison", "wither", "health_boost", "absorption", "saturation",
    "glowing", "levitation", "luck", "unluck", "slow_falling", "conduit_power",
    "dolphins_grace", "bad_omen", "hero_of_the_village", "darkness", "trial_omen",
    "raid_omen", "wind_charged", "weaving", "oozing", "infested"))}

INSTANT = frozenset({"instant_health", "instant_damage"})
INFINITE = -1
FIRE_REASONS = frozenset({"火焰", "燃烧", "岩浆", "高温地面"})
UNBLOCKABLE = frozenset({"kill", "虚空"})        # bypass resistance (#bypasses_resistance)

FLAG_AMBIENT, FLAG_PARTICLES, FLAG_ICON = 0x01, 0x02, 0x04


@dataclass
class Effect:
    amplifier: int
    duration: int                 # ticks; INFINITE (-1) never runs out
    ambient: bool = False
    particles: bool = True
    icon: bool = True

    @property
    def flags(self) -> int:
        return ((FLAG_AMBIENT if self.ambient else 0) | (FLAG_PARTICLES if self.particles else 0)
                | (FLAG_ICON if self.icon else 0))


def short(name: str) -> str:
    return str(name).removeprefix("minecraft:")


def active(conn) -> dict:
    effects = getattr(conn, "effects", None)
    if effects is None:
        effects = {}
        conn.effects = effects
    return effects


def level(conn, name: str) -> int:
    """Effect level (amplifier + 1), 0 when the player does not have it."""
    effect = active(conn).get(short(name))
    return effect.amplifier + 1 if effect is not None else 0


# ------------------------------------------------------------ packets

async def _send_effect(conn, name: str, effect: Effect):
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "entity_effect")
    if pid is None:
        return
    await conn.send_packet(pid, write_varint(conn.entity_id) + write_varint(EFFECT_IDS[name])
                           + write_varint(effect.amplifier) + write_varint(effect.duration)
                           + write_ubyte(effect.flags))


async def _send_remove(conn, name: str):
    from protocol.data_types import write_varint
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "remove_entity_effect")
    if pid is None:
        return
    await conn.send_packet(pid, write_varint(conn.entity_id) + write_varint(EFFECT_IDS[name]))


async def send_all(conn):
    """Every active effect (after joining or respawning)."""
    for name, effect in active(conn).items():
        await _send_effect(conn, name, effect)


# ------------------------------------------------------------ give / remove

async def give(conn, name: str, duration: int, amplifier: int = 0, server=None,
               ambient: bool = False, particles: bool = True, icon: bool = True) -> bool:
    """Apply an effect (vanilla MobEffectInstance.update rules). Returns False if it did nothing."""
    name = short(name)
    if name not in EFFECT_IDS:
        raise ValueError(f"unknown effect: {name}")
    amplifier = max(0, min(255, int(amplifier)))
    if name in INSTANT:
        await _apply_instant(conn, name, amplifier, server)
        return True
    current = active(conn).get(name)
    if current is not None:
        longer = current.duration != INFINITE and (duration == INFINITE or duration > current.duration)
        if amplifier < current.amplifier or (amplifier == current.amplifier and not longer):
            return False
    effect = Effect(amplifier, int(duration), ambient, particles, icon)
    active(conn)[name] = effect
    await _send_effect(conn, name, effect)
    return True


async def remove(conn, name: str) -> bool:
    name = short(name)
    if active(conn).pop(name, None) is None:
        return False
    await _send_remove(conn, name)
    return True


async def clear(conn) -> int:
    names = list(active(conn))
    for name in names:
        await remove(conn, name)
    return len(names)


async def _apply_instant(conn, name: str, amplifier: int, server):
    from handlers.play.join import _send_update_health, _damage_player
    if name == "instant_health":
        conn.health = min(20.0, conn.health + float(4 << min(amplifier, 30)))
        await _send_update_health(conn)
    elif server is not None:
        await _damage_player(conn, float(6 << min(amplifier, 30)), "魔法", server)


# ------------------------------------------------------------ every tick

def _every(base: int, amplifier: int) -> int:
    return max(1, base >> amplifier)


async def tick(conn, server, tick_count: int):
    """Run one tick of every effect: periodic heal / damage, then the durations."""
    effects = active(conn)
    if not effects:
        return
    from handlers.play.join import _damage_player, _send_update_health
    for name, effect in list(effects.items()):
        age = tick_count
        if name == "regeneration" and age % _every(50, effect.amplifier) == 0 and conn.health < 20.0:
            conn.health = min(20.0, conn.health + 1.0)
            await _send_update_health(conn)
        elif name == "poison" and age % _every(25, effect.amplifier) == 0 and conn.health > 1.0:
            await _damage_player(conn, 1.0, "中毒", server)
        elif name == "wither" and age % _every(40, effect.amplifier) == 0:
            await _damage_player(conn, 1.0, "凋零", server)
        elif name == "saturation":
            conn.food = min(20, conn.food + effect.amplifier + 1)
            conn.saturation = min(float(conn.food), conn.saturation + 2.0 * (effect.amplifier + 1))
            await _send_update_health(conn)
        if effect.duration != INFINITE:
            effect.duration -= 1
            if effect.duration <= 0:
                await remove(conn, name)


# ------------------------------------------------------------ rules used elsewhere

def damage_taken(conn, amount: float, reason: str) -> float:
    """Damage after fire resistance and resistance."""
    if reason in FIRE_REASONS and level(conn, "fire_resistance"):
        return 0.0
    resistance = level(conn, "resistance")
    if resistance and reason not in UNBLOCKABLE:
        amount *= max(0.0, 1.0 - 0.2 * resistance)
    return amount


def fall_damage(conn, distance: float) -> float:
    if level(conn, "slow_falling"):
        return 0.0
    return max(0.0, distance - 3.0 - level(conn, "jump_boost"))


def breathes_underwater(conn) -> bool:
    return bool(level(conn, "water_breathing") or level(conn, "conduit_power"))


def attack_bonus(conn) -> float:
    """Change of the attack damage attribute: +3 per strength level, -4 per weakness level."""
    return 3.0 * level(conn, "strength") - 4.0 * level(conn, "weakness")


# ------------------------------------------------------------ saving

def to_save(conn) -> list[dict]:
    return [{"id": "minecraft:" + name, "amplifier": e.amplifier, "duration": e.duration,
             "ambient": e.ambient, "show_particles": e.particles, "show_icon": e.icon}
            for name, e in active(conn).items()]


def from_save(conn, entries) -> None:
    effects = {}
    for entry in entries or ():
        try:
            name = short(entry.get("id", ""))
            if name in EFFECT_IDS and name not in INSTANT:
                effects[name] = Effect(int(entry.get("amplifier", 0)), int(entry.get("duration", 0)),
                                       bool(entry.get("ambient", False)),
                                       bool(entry.get("show_particles", True)),
                                       bool(entry.get("show_icon", True)))
        except (AttributeError, TypeError, ValueError):
            continue
    conn.effects = effects
