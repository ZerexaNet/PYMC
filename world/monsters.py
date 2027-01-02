"""What monsters do besides chasing: baby zombies, burning in daylight and the effects of their hits (1.21.1)."""

from __future__ import annotations

import math
import random

from protocol.nbt import NbtByte

ZOMBIES = frozenset({"zombie", "husk", "zombie_villager"})
SKELETONS = frozenset({"skeleton", "stray", "bogged"})
UNDEAD = ZOMBIES | SKELETONS
SUN_SENSITIVE = UNDEAD - {"husk"}
SUN_FIRE_TICKS = 160
BABY_CHANCE = 0.05

_rng = random.Random()


# ---------------------------------------------------------------- spawning

def set_baby(mob, baby: bool) -> None:
    """Zombie.setBaby"""
    mob.baby_zombie = bool(baby) and mob.mob_type in ZOMBIES
    mob.refresh_profile()


def finalize_spawn(mob, rng, group: dict, server=None) -> None:
    """Zombie.finalizeSpawn: the first zombie decides whether the whole group are babies. Without chicken
    jockeys and the random bonuses. Equipment: world/mob_equipment.py."""
    if mob.mob_type == "slime":
        from .slime import set_size
        set_size(mob, 1 << rng.randrange(3), True)
    if mob.mob_type in ZOMBIES:
        if group.setdefault("baby_zombies", rng.random() < BABY_CHANCE):
            set_baby(mob, True)
    from . import mob_equipment
    mob_equipment.finalize_spawn(mob, rng, server)
    if rng.random() < 0.05:
        mob.kept_nbt["LeftHanded"] = NbtByte(1)


def tick_arrows(entity) -> None:
    """LivingEntity.tick: the arrows that stick in a mob or a player fall off one by one"""
    if entity.arrow_time <= 0:
        entity.arrow_time = 20 * (30 - entity.arrow_count)
    entity.arrow_time -= 1
    if entity.arrow_time <= 0:
        entity.arrow_count -= 1


# ---------------------------------------------------------------- fire

def sees_sky(server, x: int, y: int, z: int) -> bool:
    """Level.canSeeSky: nothing above takes light away from the sky"""
    from .lighting import _light_tables
    chunk = server.world_storage.load_generated_chunk(x >> 4, z >> 4)
    if chunk is None:
        return False
    opacity = _light_tables()[0]
    x, z = x & 15, z & 15
    return all(not chunk[level][z][x] or opacity[chunk[level][z][x]] == 0
               for level in range(len(chunk) - 1, max(0, y + 64) - 1, -1))


def is_wet(mob, server) -> bool:
    """Entity.isInWaterRainOrBubble"""
    from .random_ticks import _WATER_BLOCKS, _name_props
    x, y, z = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
    name, props = _name_props(server.get_block_at(x, y, z))
    if name in _WATER_BLOCKS or props.get("waterlogged") == "true":
        return True
    if getattr(server, "weather", "clear") not in ("rain", "thunder"):
        return False
    from .lightning import _rains_in_biome, motion_blocking_height
    top = math.floor(mob.y + mob.profile.get("height", 1.8))
    height = motion_blocking_height(server, x, z)
    return height is not None and height <= top and _rains_in_biome(server, x, top, z)


def tick(mob, server) -> None:
    """The fire part of Entity.baseTick, and the sun part of Zombie.aiStep and AbstractSkeleton.aiStep."""
    if mob.fire_ticks > 0:
        if is_wet(mob, server):
            mob.fire_ticks = 0
        else:
            if mob.fire_ticks % 20 == 0:
                server.entity_manager.mob_events.append(("burn", mob))
            mob.fire_ticks -= 1
    if mob.mob_type in SUN_SENSITIVE and in_sunlight(mob, server) and not is_wet(mob, server):
        from .mob_equipment import helmet_in_sun
        if not helmet_in_sun(mob, server):
            mob.fire_ticks = max(mob.fire_ticks, SUN_FIRE_TICKS)


def in_sunlight(mob, server) -> bool:
    """The daylight part of Mob.isSunBurnTick and EnderMan.customServerAiStep: true in some of the ticks in the sun"""
    roll = _rng.random() * 30.0
    if roll >= 1.2:                                 # full brightness: the cheap test first
        return False
    from .daylight_detector import _weather, sky_darken
    darken = sky_darken(int(getattr(server, "world_time", 0)), *_weather(server))
    if darken >= 4:                                 # Level.isDay
        return False
    level = (15 - darken) / 15.0                    # under the open sky, which is checked below
    brightness = level / (4.0 - 3.0 * level)
    if brightness <= 0.5 or roll >= (brightness - 0.4) * 2.0:
        return False
    eye = math.floor(mob.y + mob.profile.get("height", 1.8) * 0.9)
    return sees_sky(server, math.floor(mob.x), eye, math.floor(mob.z))


async def burn(mob, server, damage_type: str = "minecraft:on_fire") -> None:
    """One second of fire, or water for an enderman: 1 damage"""
    from handlers.play.combat import _broadcast_entity_hurt, damage_mob
    before = mob.health + mob.absorption
    killed = damage_mob(server, mob, 1.0, damage_type=damage_type)
    if killed or mob.health + mob.absorption < before:
        await _broadcast_entity_hurt(server, mob.entity_id, mob.x, mob.z, damage_type=damage_type, dead=killed)


# ---------------------------------------------------------------- hits

def was_hurt(mob, server, attacker) -> None:
    """What a mob does when it lost health and lives. ``attacker``: a player, a mob or None."""
    if getattr(mob, "mob_type", None) == "wolf":
        from .wolf import hurt
        hurt(mob, server, attacker)
        return
    if getattr(mob, "mob_type", None) == "polar_bear":
        from .polar_bear import hurt
        hurt(mob, server, attacker)
        return
    if getattr(mob, "panda", None) is not None:
        from .panda import hurt
        hurt(mob, server, attacker)
        return
    if getattr(mob, "llama", None) is not None:
        from .llama import hurt
        hurt(mob, server, attacker)
        return
    if not hasattr(attacker, "inventory_obj"):
        attacker = None
    if getattr(mob, "animal", None) is not None:
        if mob.saddlebags is not None and random.randrange(3) == 0:
            from .horse import rear
            rear(mob)
        if mob.mob_type == "parrot":
            mob.sitting = False
        mob.panic_ticks = 40                        # LivingEntity.getLastDamageSource forgets it after 40 ticks
    elif getattr(mob, "mob_type", None) == "enderman":
        from .enderman import hurt
        hurt(mob, server, attacker)
    elif getattr(mob, "mob_type", None) in UNDEAD | {"creeper", "spider"}:
        from .hunting import hurt
        hurt(mob, attacker)


def moon_brightness(server) -> float:
    """LevelTimeAccess.getMoonBrightness"""
    from .daylight_detector import _day_time
    return (1.0, 0.75, 0.5, 0.25, 0.0, 0.25, 0.5, 0.75)[_day_time(server) // 24000 % 8]


def local_difficulty(server) -> float:
    """DifficultyInstance.getEffectiveDifficulty. PyMC does not count how long a chunk was inhabited, so that
    part is 0 and the value is that of a new chunk."""
    name = str(server.config.get("difficulty", "normal")).lower()
    if name == "peaceful":
        return 0.0
    from .daylight_detector import _day_time
    days = _day_time(server)
    time_part = max(0.0, min(1.0, (days - 72000) / 1440000.0)) * 0.25
    moon_part = max(0.0, min(time_part, moon_brightness(server) * 0.25))
    if name == "easy":
        moon_part *= 0.5
    return {"easy": 1, "hard": 3}.get(name, 2) * (0.75 + time_part + moon_part)


def special_multiplier(server) -> float:
    """DifficultyInstance.getSpecialMultiplier"""
    if not getattr(server, "config", None):
        return 0.0
    return max(0.0, min(1.0, (local_difficulty(server) - 2.0) / 2.0))


async def after_hit(mob, player, server) -> None:
    """Zombie, Husk .doHurtTarget and Fire Aspect of the held item, once the hit did damage."""
    from .item_properties import get_enchantment_level
    from .mob_equipment import MAIN, item
    from handlers.play.effects import apply_effects
    from .effects import EffectInstance
    kind = mob.mob_type
    if kind in ZOMBIES and mob.fire_ticks > 0:
        difficulty = local_difficulty(server)
        if _rng.random() < difficulty * 0.3:
            player.fire_ticks = max(getattr(player, "fire_ticks", 0), 40 * int(difficulty))
    fire_aspect = get_enchantment_level(item(mob, MAIN), "fire_aspect")
    if fire_aspect > 0:
        player.fire_ticks = max(getattr(player, "fire_ticks", 0), 80 * fire_aspect)
    hunger = 140 * int(local_difficulty(server)) if kind == "husk" and item(mob, MAIN) is None else 0
    if hunger > 0:
        await apply_effects(player, [EffectInstance("hunger", 0, hunger)])
