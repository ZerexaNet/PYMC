"""Parrots (vanilla 1.21.1 Parrot, ShoulderRidingEntity).

What tame ones share with dogs is in world/wolf.py, how they fly in world/flying.py, and the shoulders of the players
in world/shoulders.py.
"""

from __future__ import annotations

import math
import random
from functools import cache

COATS = 5                                           # red_blue, blue, green, yellow_blue, gray
IMITATED = frozenset((
    "blaze", "bogged", "breeze", "cave_spider", "creeper", "drowned", "elder_guardian", "ender_dragon", "endermite", "evoker",
    "ghast", "guardian", "hoglin", "husk", "illusioner", "magma_cube", "phantom", "piglin", "piglin_brute", "pillager",
    "ravager", "shulker", "silverfish", "skeleton", "slime", "spider", "stray", "vex", "vindicator", "warden", "witch",
    "wither", "wither_skeleton", "zoglin", "zombie", "zombie_villager"))
RIDE_COOLDOWN = 100
COOKIE = "minecraft:cookie"                         # parrot_poisonous_food
_rng = random.Random()


def voice(rng=_rng) -> float:
    """Parrot.getPitch"""
    return (rng.random() - rng.random()) * 0.2 + 1.0


def imitation(server, entity) -> str | None:
    """Parrot.imitateNearbyMobs: the sound of a monster within 20 blocks"""
    from .fleeing import mobs_by_type
    if _rng.randrange(2):
        return None
    near = [other for kind, others in mobs_by_type(server).items() if kind in IMITATED for other in others
            if max(abs(other.x - entity.x), abs(other.y - entity.y), abs(other.z - entity.z)) <= 20.0]
    found = _rng.choice(near) if near else None
    if found is None or found.silent:
        return None
    return "entity.parrot.imitate." + {"cave_spider": "spider"}.get(found.mob_type, found.mob_type)


def try_to_tame(mob, player, server) -> None:
    from .animals import _queue
    from .wolf import EVENT_HEARTS, EVENT_SMOKE, tame
    if _rng.randrange(10):
        _queue(server, ("status", mob, EVENT_SMOKE))
        return
    tame(mob, player, server)
    _queue(server, ("status", mob, EVENT_HEARTS))


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    from . import animals
    from .wolf import _follow
    flight = mob.flight
    if not _rng.randrange(400) and not mob.silent and (sound := imitation(server, mob)):
        animals._queue(server, ("sound", mob, sound, 0.7, voice()))
    if (mob.panic_ticks or mob.panic_to) and animals._panic(mob, server):
        mob.sits, flight.doing, flight.to = False, None, None
        return True
    if mob.tame and mob.sitting and not mob.in_water and (mob.on_ground or mob.sits):
        if not mob.sits:
            mob.sits, flight.doing, flight.to = True, None, None
            mob.nav.stop()
        mob.vx = mob.vz = 0.0
        return True
    mob.sits = False
    if mob.tame and _land_on_shoulder(mob, server):
        return True
    if flight.doing is None and _follow(mob, server, 1.0, 5.0):
        return True
    if not _wander(mob, server) and not _join(mob, server):
        _look_around(mob, server)
    return True


def _land_on_shoulder(mob, server) -> bool:
    """LandOnOwnersShoulderGoal"""
    from .arrows import _overlap, box_of
    from .shoulders import put
    from .wolf import owner_of
    owner = owner_of(mob, server) if mob.age_ticks > RIDE_COOLDOWN and not mob.sitting else None
    if owner is None or not _overlap(box_of(mob), box_of(owner)) or not put(owner, mob, server):
        return False
    mob.alive = False
    return True


def _wander(mob, server) -> bool:
    """ParrotWanderGoal"""
    from .flying import place_above_ground
    from .pathfinding import follow, plan
    flight = mob.flight
    if flight.doing != "wander":
        if (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(60):
            return False
        flight.to = _perch(mob, server) or place_above_ground(mob, server)
        if flight.to is None:
            return False
        flight.doing, flight.friend = "wander", None
        mob.nav.stop()
    if flight.to is not None:
        if plan(mob, server, *flight.to, 1) is None:
            return True                             # its turn comes
        flight.to = None
    if follow(mob, float(mob.profile["speed"])):
        return True
    flight.doing = None
    return False


@cache
def _trees() -> frozenset[int]:
    """States of leaves and logs"""
    from .chunk_io import STATE_ID_TO_BLOCK
    return frozenset(state for state, (name, _) in STATE_ID_TO_BLOCK.items()
                     if name.endswith(("_leaves", "_log", "_wood", "_hyphae", "crimson_stem", "warped_stem")))


def _perch(mob, server) -> tuple | None:
    """ParrotWanderGoal.getTreePos: the first place on a tree around it"""
    trees, get = _trees(), server.get_block_at
    own = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
    for z in range(math.floor(mob.z - 3.0), math.floor(mob.z + 3.0) + 1):
        for y in range(math.floor(mob.y - 6.0), math.floor(mob.y + 6.0) + 1):
            for x in range(math.floor(mob.x - 3.0), math.floor(mob.x + 3.0) + 1):
                if get(x, y - 1, z) in trees and get(x, y, z) == 0 == get(x, y + 1, z) and (x, y, z) != own:
                    return x + 0.5, float(y), z + 0.5
    return None


def _join(mob, server) -> bool:
    """FollowMobGoal: up to 3 blocks from some other mob"""
    from .fleeing import mobs_by_type
    from .pathfinding import walk
    flight, friend = mob.flight, mob.flight.friend
    if friend is None:
        if (mob.age_ticks + mob.entity_id) % 10:
            return False
        friend = next((other for kind, others in mobs_by_type(server).items() if kind != "parrot" for other in others
                       if abs(other.x - mob.x) <= 7.5 and abs(other.z - mob.z) <= 7.5 and abs(other.y - mob.y) <= 8.0), None)
        if friend is None or mob.distance_squared_to(friend.x, friend.y, friend.z) <= 9.0:
            return False
        flight.friend = friend
        mob.nav.stop()
    if friend.alive and mob.distance_squared_to(friend.x, friend.y, friend.z) > 9.0 and (
            walk(mob, server, friend.x, friend.y, friend.z, float(mob.profile["speed"]), 1) or mob.nav.search is not None):
        return True
    flight.friend = None
    mob.nav.stop()
    return False


def _look_around(mob, server) -> None:
    """LookAtPlayerGoal"""
    if mob.look_time <= 0 and _rng.random() < 0.02:
        mob.look_time = _rng.randint(40, 79)
    if mob.look_time > 0:
        mob.look_time -= 1
        player = mob._nearest_player(server, float(mob.profile["look_range"]))
        if player is not None:
            mob._look_at(player.x, player.y, player.z)
