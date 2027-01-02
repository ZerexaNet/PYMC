"""Mobs that keep away from others: AvoidEntityGoal (vanilla 1.21.1)."""

from __future__ import annotations

import math
import random

_rng = random.Random()


def mobs_by_type(server) -> dict[str, list]:
    """The living mobs of each type, collected once per tick."""
    manager = getattr(server, "entity_manager", None)
    if manager is None:
        return {}
    cached = getattr(manager, "mobs_by_type", None)
    if cached is not None and cached[0] == manager.tick_stamp:
        return cached[1]
    found: dict[str, list] = {}
    for mob in manager.of_kind("mob"):
        if mob.health > 0:
            found.setdefault(mob.mob_type, []).append(mob)
    manager.mobs_by_type = manager.tick_stamp, found
    return found


def nearest_seen(mob, others, reach: float, server, height: float = 4.0):
    """Level.getNearestEntity of those in its box that it can see"""
    from .hunting import sees
    near = [(d, k, other) for k, other in enumerate(others) if abs(other.x - mob.x) <= reach
            and abs(other.z - mob.z) <= reach and abs(other.y - mob.y) <= height and other is not mob
            and (d := mob.distance_squared_to(other.x, other.y, other.z)) <= reach * reach]
    return next((other for _, _, other in sorted(near, key=lambda entry: entry[:2]) if sees(mob, other, server)), None)


def place_away(mob, server, x: float, z: float) -> tuple | None:
    """DefaultRandomPos.getPosAway(mob, 16, 7): a place to stand on, somewhere on the other side"""
    from . import pathfinding as pf
    view, away = pf.view_of(server), math.atan2(mob.z - z, mob.x - x)
    for _ in range(10):
        angle = away + (_rng.random() - 0.5) * math.pi
        far = math.sqrt(_rng.random()) * 16 * math.sqrt(2.0)
        dx, dz = math.cos(angle) * far, math.sin(angle) * far
        if abs(dx) > 16 or abs(dz) > 16:
            continue
        bx, bz = math.floor(mob.x + dx), math.floor(mob.z + dz)
        y = pf.settle(view, bx, math.floor(mob.y + 0.5), bz)
        if abs(y - mob.y) <= 7.5 and view.walk(bx, y, bz) == pf.WALKABLE:
            return bx + 0.5, y, bz + 0.5
    return None


def place_near(mob, server, flat: int, high: int, rng=_rng) -> tuple | None:
    """DefaultRandomPos.getPos: a random place to stand on, not further than this"""
    from . import pathfinding as pf
    view = pf.view_of(server)
    for _ in range(10):
        x, z = mob.x + rng.randint(-flat, flat), mob.z + rng.randint(-flat, flat)
        y = pf.settle(view, math.floor(x), math.floor(mob.y + 0.5), math.floor(z))
        if (math.hypot(x - mob.x, z - mob.z) >= 1.0 and abs(y - mob.y) <= high + 0.5
                and view.walk(math.floor(x), y, math.floor(z)) == pf.WALKABLE):
            return x, y, z
    return None


def avoid(mob, server, enemies, walks: float, sprints: float) -> bool:
    """``enemies``: a function with the nearest one it runs from, or None. ``walks``, ``sprints``: its speeds further and nearer than 7
    blocks. True while it runs."""
    from . import pathfinding as pf
    enemy = mob.flees_from
    if enemy is None:
        if (mob.age_ticks + mob.entity_id) % 2:     # goals start every second tick
            return False
        enemy = enemies(mob, server)
        place = place_away(mob, server, enemy.x, enemy.z) if enemy is not None else None
        if place is None or ((enemy.x - place[0]) ** 2 + (enemy.y - place[1]) ** 2 + (enemy.z - place[2]) ** 2
                             < mob.distance_squared_to(enemy.x, enemy.y, enemy.z)):
            return False
        mob.nav.stop()
        mob.flees_from, mob.flees_to = enemy, place
    if mob.flees_to is not None:
        if pf.plan(mob, server, *mob.flees_to) is None:
            return True                             # its turn comes
        mob.flees_to = None
    near = mob.distance_squared_to(enemy.x, enemy.y, enemy.z) < 49.0
    if pf.follow(mob, sprints if near else walks):
        return True
    mob.flees_from = None
    return False
