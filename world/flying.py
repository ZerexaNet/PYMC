"""Mobs that fly (FlyingMoveControl, FlyingPathNavigation and FlyNodeEvaluator, 1.21.1).

Goals use pathfinding.plan(), walk() and follow() as for the mobs on the ground; those come here for a mob with a
``flight``. ``follow`` only says where it pushes itself in this tick, ``move`` does it.
"""

from __future__ import annotations

import math
import random
from itertools import product

from . import mob_physics
from .pathfinding import (COCOA, DAMAGE_FIRE, DAMAGE_OTHER, FENCE, LAVA, OPEN, WALKABLE, WATER, _AROUND, _NEAR, _advance,
                          _Search)

KINDS = ("parrot",)
AIR_PUSH, DRAG, GROUND_DRAG, GRAVITY = 0.02, 0.91, 0.546, 0.08
# what the block below makes of an open one; anything else that is not open, walkable or water makes it walkable
_ABOVE = {LAVA: DAMAGE_FIRE, DAMAGE_FIRE: DAMAGE_FIRE, DAMAGE_OTHER: DAMAGE_OTHER, COCOA: COCOA, FENCE: FENCE,
          OPEN: OPEN, WALKABLE: OPEN, WATER: OPEN}
# every step to one of the 26 neighbours, with the steps that have to be free for it
_STEPS = tuple((step, tuple(part for part in product(*((0, v) if v else (0,) for v in step)) if any(part) and part != step))
               for step in sorted(product((-1, 0, 1), repeat=3), key=lambda s: sum(map(abs, s))) if any(step))
_rng = random.Random()


class Flight:
    __slots__ = ("push", "factor", "to", "doing", "friend")

    def __init__(self):
        self.push = None                            # the direction of this tick: x, z (length 1) and up or down
        self.factor = 1.0                           # the speed modifier of the goal
        self.to = self.doing = self.friend = None


class FlySearch(_Search):
    """FlyNodeEvaluator"""

    def walker(self):
        view, known, at = self.view, self.view.air, self.at
        raw = view.raw

        def kind(x, y, z):
            key = x, y, z
            found = known.get(key)
            if found is None:
                found = raw(x, y, z)
                if found == OPEN and y > -64:
                    found = _ABOVE.get(raw(x, y - 1, z), WALKABLE)
                if found in (OPEN, WALKABLE):
                    for dx, dy, dz in _AROUND:
                        near = raw(x + dx, y + dy, z + dz)
                        if near in _NEAR:
                            found = _NEAR[near]
                            break
                known[key] = found
            return OPEN if found == FENCE and (x, y - 1, z) == at and raw(x, y, z) == OPEN else found
        return kind

    def start(self):
        mob, view = self.mob, self.view
        x, y, z = self.at[0], math.floor(mob.y + 0.5), self.at[2]
        while view.raw(x, y, z) == WATER:
            y += 1
        half = self.width / 2
        sides = [(math.floor(mob.x + a), level, math.floor(mob.z + b)) for level in (y, y + 1)
                 for a in (-half, half) for b in (-half, half)]
        place = next((p for p in ((x, y, z), *sides) if self.costs[self.type(*p)] >= 0), (x, y, z))
        node = self.node(*place)
        node.type = self.type(*place)
        node.cost = self.costs[node.type]
        return node

    def neighbours(self, at) -> list:
        free, found = {}, []
        for step, parts in _STEPS:
            node = free[step] = self.reached(at.x + step[0], at.y + step[1], at.z + step[2])
            if node is not None and not node.closed and all(free[part] is not None for part in parts):
                found.append(node)
        return found

    def reached(self, x, y, z):
        kind = self.type(x, y, z)
        cost = self.costs[kind]
        return self.reach(x, y, z, kind, cost + (kind == WALKABLE)) if cost >= 0 else None

    def points(self, nodes) -> list[tuple]:
        return [(n.x + 0.5, n.y, n.z + 0.5, n.y, n.cost) for n in nodes]

    def straight(self, x: float, y: float, z: float) -> bool:
        mob = self.mob
        way = x - mob.x, y - mob.y, z - mob.z
        length = math.sqrt(sum(v * v for v in way))
        if length > float(mob.profile.get("follow_range", 16.0)):
            return False
        steps, seen = max(1, math.ceil(length * 2)), None
        for k in range(1, steps + 1):
            px, py, pz = mob.x + way[0] * k / steps, mob.y + way[1] * k / steps, mob.z + way[2] * k / steps
            at = math.floor(px), math.floor(py), math.floor(pz)
            if at != seen and self.type(*at) not in (OPEN, WALKABLE):
                return False
            seen = at
            if not mob_physics.is_free(self.view.server, mob, px, py, pz, 0.01):
                return False
        return True


def follow(mob, speed: float) -> bool:
    """FlyingPathNavigation.tick and FlyingMoveControl.tick"""
    nav, flight = mob.nav, mob.flight
    _advance(mob, nav)
    flight.push = None
    if nav.done:
        return False
    flight.factor = factor = speed / float(mob.profile["speed"])
    if nav.check_at is None or mob.age_ticks - nav.check_at > 100:          # doStuckDetection
        least = (float(mob.profile["flying_speed"]) * factor) ** 2 * 25.0
        if nav.check_at is not None and mob.distance_squared_to(*nav.check_from) < least ** 2:
            nav.points, nav.index, nav.reached, nav.wait, nav.search = [], 0, False, 20, None
            return False
        nav.check_at, nav.check_from = mob.age_ticks, (mob.x, mob.y, mob.z)
    x, y, z = nav.points[nav.index][:3]
    dx, dy, dz = x - mob.x, y - mob.y, z - mob.z
    flat = math.hypot(dx, dz)
    if flat * flat + dy * dy < 2.5e-7:
        return True
    if flat > 1.0e-4:
        mob.yaw = math.degrees(math.atan2(-dx, dz))
        dx, dz = dx / flat, dz / flat
    flight.push = dx, 1.0 if dy > 0.0 else -1.0, dz
    return True


def move(mob, server) -> None:
    """LivingEntity.travel for a FlyingAnimal; without a push it sinks slowly (Parrot.calculateFlapping)"""
    flight = mob.flight
    push, flight.push = flight.push, None
    if push is None and mob.on_ground or mob_physics.in_water(mob, server):
        if push is not None:
            mob.vx, mob.vy, mob.vz = mob.vx * 0.8 + push[0] * 0.02, mob.vy + push[1] * 0.02, mob.vz * 0.8 + push[2] * 0.02
        mob_physics.move(mob, server)
        return
    mob.in_water, drag = False, GROUND_DRAG if mob.on_ground else DRAG
    if push is not None:
        if mob.on_ground:
            speed = float(mob.attributes.value("generic.movement_speed")) * flight.factor
            power = speed * speed
        else:
            power = float(mob.profile["flying_speed"]) * flight.factor * AIR_PUSH
        mob.vx += push[0] * power * 0.98
        mob.vy += push[1] * power
        mob.vz += push[2] * power * 0.98
    vx, vy, vz = mob.vx, mob.vy, mob.vz
    dx, new_y, dz, landed = mob_physics.collide(server, mob, vx, vy, vz)
    stopped = abs(new_y - (mob.y + vy)) > 1.0e-7
    mob.x, mob.y, mob.z = mob.x + dx, new_y, mob.z + dz
    mob.hit_wall, mob.on_ground, mob.support = dx != vx or dz != vz, landed, None
    mob.vx, mob.vz = (vx if dx == vx else 0.0) * drag, (vz if dz == vz else 0.0) * drag
    mob.vy = ((0.0 if stopped else vy) - (GRAVITY if push is None and not mob.no_gravity else 0.0)) * drag
    if landed:
        mob.vy = 0.0
    elif mob.vy < 0.0:
        mob.vy *= 0.6


# ---------------------------------------------------------------- places to fly to

def place_above_ground(mob, server) -> tuple | None:
    """WaterAvoidingRandomFlyingGoal.getPosition: HoverRandomPos, or else AirAndWaterRandomPos, ahead of it"""
    from .pathfinding import view_of
    raw, ahead = view_of(server).raw, math.radians(mob.yaw) + math.pi / 2
    search = FlySearch(view_of(server), mob)

    def solid(x, y, z) -> bool:
        return raw(x, y, z) not in (OPEN, WATER)
    for hovers in (True, False):
        for _ in range(10):
            angle = ahead + (2.0 * _rng.random() - 1.0) * math.pi / 2
            far = math.sqrt(_rng.random()) * 8 * math.sqrt(2.0)
            dx, dz = math.cos(angle) * far, math.sin(angle) * far
            if abs(dx) > 8 or abs(dz) > 8:
                continue
            x, z = math.floor(mob.x + dx), math.floor(mob.z + dz)
            y = math.floor(mob.y) + (_rng.randint(-7, 7) if hovers else _rng.randint(-6, 2))
            if not -64 < y < 319 or (hovers and not solid(x, y - 1, z)):
                continue
            if solid(x, y, z):
                while y < 319 and solid(x, y, z):
                    y += 1
                top = y + (_rng.randint(1, 3) if hovers else 0)
                while y < top and not solid(x, y + 1, z):
                    y += 1
            if raw(x, y, z) != WATER and search.costs[search.type(x, y, z)] == 0:
                return x + 0.5, float(y), z + 0.5
    return None
