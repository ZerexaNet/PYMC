"""Rabbits: they hop, run from players, wolves and monsters, and eat carrots off the field (vanilla 1.21.1 Rabbit)."""

from __future__ import annotations

import math
import random

# Rabbit.Variant -> id. "evil" is the killer bunny: it only looks like one here.
COATS = {"brown": 0, "white": 1, "black": 2, "white_splotched": 3, "gold": 4, "salt": 5, "evil": 99}
# tags of biomes
SNOWY = frozenset({"snowy_plains", "ice_spikes", "frozen_ocean", "snowy_taiga", "frozen_river", "snowy_beach",
                   "frozen_peaks", "jagged_peaks", "snowy_slopes", "grove"})
_GOLD = frozenset({"desert"})
EVENT_JUMP = 1
RAID_RANGE = 16
# The ground speed is 2.16 times the square of movement speed 0.3 times the goal's modifier; the profile has 0.6.
PER_SPEED = 2.16
_rng = random.Random()


def factor(modifier: float) -> float:
    """What a goal's speed modifier makes of the profile's speed"""
    return (modifier / 0.6) ** 2


def random_coat(mob, server, rng=_rng) -> str:
    """Rabbit.getRandomRabbitVariant"""
    from .advancement_triggers import biome_at
    at = tuple(math.floor(v) for v in (mob.x, mob.y, mob.z))
    biome = (biome_at(server, *at) if getattr(server, "world_storage", None) is not None else None) or ""
    biome, roll = biome.removeprefix("minecraft:"), rng.randrange(100)
    if biome in SNOWY:
        return "white" if roll < 80 else "white_splotched"
    if biome in _GOLD:
        return "gold"
    return "brown" if roll < 50 else "salt" if roll < 90 else "black"


def child_coat(mob, partner, server) -> str:
    if _rng.randrange(20) == 0:
        return random_coat(mob, server)
    return partner.coat if _rng.random() < 0.5 else mob.coat


def _enemy(mob, server):
    from .enderman import _attackable
    from .entities import MOB_PROFILES
    from .fleeing import mobs_by_type, nearest_seen
    mobs = mobs_by_type(server)
    monsters = [m for kind, group in mobs.items() if kind != "slime" and MOB_PROFILES[kind]["category"] == "hostile"
                for m in group]
    return (nearest_seen(mob, [p for p in server.get_online_players() if _attackable(p)], 8.0, server, 3.0)
            or nearest_seen(mob, mobs.get("wolf", ()), 10.0, server, 3.0)
            or nearest_seen(mob, monsters, 4.0, server, 3.0))


def goals(mob, server) -> bool:
    from . import animals
    from .fleeing import avoid
    if mob.on_ground and mob.airborne:              # Rabbit.setLandingDelay
        mob.airborne, mob.hop_wait = False, 1 if mob.hop_power >= 2.2 * 0.3 - 1.0e-6 else 10
        mob.vx = mob.vz = 0.0
    if mob.more_carrots > 0:
        mob.more_carrots = max(0, mob.more_carrots - _rng.randrange(3))
    speed = float(mob.profile["speed"])
    if (animals.goals(mob, server) or avoid(mob, server, _enemy, speed * factor(2.2), speed * factor(2.2))
            or _raid(mob, server, speed * factor(0.7))):
        mob.target_x = mob.target_y = mob.target_z = None
        mob.look_time = 0
    else:
        mob._tick_passive_ai(server)
    if mob.airborne and mob.on_ground:              # it jumps in this tick
        animals._queue(server, ("status", mob, EVENT_JUMP))
        pitch = ((_rng.random() - _rng.random()) * 0.2 + 1.0) * 0.8
        animals._queue(server, ("sound", mob, "entity.rabbit.jump", 0.4, pitch))
    return True


def hop(mob, dx: float, dz: float, speed: float, rise: float) -> None:
    """One tick on the way in the direction (dx, dz): it only moves in the air (RabbitMoveControl, jumpFromGround)."""
    power = math.sqrt(max(0.0, speed) / PER_SPEED)
    if mob.on_ground:
        if mob.hop_wait > 0:
            mob.hop_wait -= 1
            mob.vx = mob.vz = 0.0
            return
        high = rise > 0.5 or mob.hit_wall
        mob.vy = (0.5 if high else 0.2 if power <= 0.6 * 0.3 + 1.0e-6 else 0.3) + 0.08     # move() takes the gravity first
        mob.hop_speed = 0.1 + 0.98 * power * power
        mob.hop_power, mob.airborne, mob.nav.jumping, mob.support = power, True, True, None
        mob.vx, mob.vz = dx * mob.hop_speed, dz * mob.hop_speed
        mob.hop_speed *= 0.546
        return
    mob.hop_speed += 0.0196 * power
    mob.vx, mob.vz = dx * mob.hop_speed, dz * mob.hop_speed
    mob.hop_speed *= 0.91


# ---------------------------------------------------------------- carrots

def _carrots(server, x: int, y: int, z: int) -> int | None:
    """The age of the carrots there"""
    from .random_ticks import _name_props
    name, props = _name_props(server.get_block_at(x, y, z))
    return int(props.get("age", 0)) if name == "minecraft:carrots" else None


def _is_field(server, x: int, y: int, z: int) -> bool:
    """Farmland with ripe carrots"""
    from .random_ticks import _name_props
    return (_name_props(server.get_block_at(x, y, z))[0] == "minecraft:farmland"
            and _carrots(server, x, y + 1, z) == 7)


def find_block(mob, server, reach: int, fits, levels=(-1, 0, -2)) -> tuple | None:
    """MoveToBlockGoal.findNearestBlock, from the middle outwards. ``levels``: the heights in the order it looks at them"""
    bx, by, bz = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
    for y in (by + level for level in levels):
        for ring in range(reach):
            for x in range(-ring, ring + 1):
                for z in (range(-ring, ring + 1) if abs(x) == ring else (-ring, ring)):
                    if fits(server, bx + x, y, bz + z):
                        return bx + x, y, bz + z
    return None


def _raid(mob, server, speed: float) -> bool:
    """RaidGardenGoal"""
    from .pathfinding import walk
    if mob.field is None:
        if mob.raid_wait > 0:
            mob.raid_wait -= 1
            return False
        mob.raid_wait = 200 + _rng.randrange(200)
        if not (getattr(server, "gamerules", None) or {}).get("mobGriefing", True) or mob.more_carrots > 0:
            return False
        mob.field, mob.raid_ticks = find_block(mob, server, RAID_RANGE, _is_field), 0
        if mob.field is None:
            return False
    x, y, z = mob.field
    mob.raid_ticks += 1
    if mob.raid_ticks > 1200 or not _is_field(server, x, y, z):
        mob.field = None
        mob.nav.stop()
        return False
    if mob.distance_squared_to(x + 0.5, y + 1.5, z + 0.5) < 1.0:
        from .animals import _queue
        _queue(server, ("carrots", mob, (x, y + 1, z)))
        mob.field, mob.more_carrots, mob.raid_wait = None, 40, 10
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
        return True
    walk(mob, server, x + 0.5, y + 1.0, z + 0.5, speed)
    return True


async def eat_carrots(mob, server, pos: tuple) -> None:
    """One bite: the carrots lose one stage of growth"""
    from handlers.play.blocks import _broadcast_block_break_effect, _broadcast_block_change
    from .editing import set_world_block
    from .random_ticks import _with
    from .vibrations import post
    age = _carrots(server, *pos)
    if not age:
        return
    old = server.get_block_at(*pos)
    state = _with(old, age=str(age - 1))
    await _broadcast_block_break_effect(server, None, *pos, old)
    set_world_block(server, *pos, state, flags=2, by_player=False)
    await _broadcast_block_change(server, *pos, state)
    post(server, "block_change", tuple(v + 0.5 for v in pos), mob)
