"""How mobs move: collision with the real block shapes, steps, water (Entity.move and LivingEntity.travel, 1.21.1)."""

from __future__ import annotations

import math
import random

from .block_shapes import _boxes_by_state, collision_boxes

WIDTHS = {"pig": 0.9, "cow": 0.9, "mooshroom": 0.9, "polar_bear": 1.4, "goat": 0.9, "fox": 0.6, "sheep": 0.9, "chicken": 0.4,
          "rabbit": 0.4, "spider": 1.4, "horse": 1.3964844, "donkey": 1.3964844, "mule": 1.3964844,
          "llama": 0.9, "trader_llama": 0.9, "parrot": 0.5, "panda": 1.3}
STEP = 0.6
JUMP = 0.42 + 0.08                                  # move() takes the gravity off first
# no FloatGoal: they walk on the ground of the water
SINKS = frozenset({"zombie", "husk", "zombie_villager", "skeleton", "stray", "bogged"})
_FULL = ((0, 0, 0, 1, 1, 1),)
_EPSILON = 1.0e-7
_rng = random.Random()


def width_of(mob) -> float:
    return mob.profile.get("width") or WIDTHS.get(mob.mob_type, 0.6) * (0.5 if mob.baby else 1.0)


def collisions(server, x0, y0, z0, x1, y1, z1) -> list:
    """The collision boxes of the blocks that touch this space. Where there is no chunk, everything is solid."""
    shapes, get_block, found = _boxes_by_state(), server.get_block_at, []
    bottom, top = math.floor(y0) - 1, math.floor(y1)            # one more below: fences are 1.5 high
    for x in range(math.floor(x0), math.floor(x1) + 1):
        for z in range(math.floor(z0), math.floor(z1) + 1):
            for y in range(top, bottom - 1, -1):
                state = get_block(x, y, z)
                boxes = shapes[state] if state is not None else _FULL if y < 320 else ()
                if not boxes or (y == bottom and boxes[-1][4] <= 1.0 and boxes[0][4] <= 1.0):
                    continue
                for a in boxes:
                    if (x + a[0] < x1 and x + a[3] > x0 and y + a[1] < y1 and y + a[4] > y0
                            and z + a[2] < z1 and z + a[5] > z0):
                        found.append((x + a[0], y + a[1], z + a[2], x + a[3], y + a[4], z + a[5]))
    return found


def _clip(boxes, mine: list, axis: int, way: float) -> float:
    """Shapes.collide on one axis: how far ``mine`` can go. Boxes it is already inside do not stop it."""
    if way == 0.0:
        return way
    b, c = (axis + 1) % 3, (axis + 2) % 3
    for box in boxes:
        if (box[b] < mine[b + 3] - _EPSILON and box[b + 3] > mine[b] + _EPSILON
                and box[c] < mine[c + 3] - _EPSILON and box[c + 3] > mine[c] + _EPSILON):
            if way > 0.0:
                room = box[axis] - mine[axis + 3]
                if room >= -_EPSILON:
                    way = min(way, max(0.0, room))
            else:
                room = box[axis + 3] - mine[axis]
                if room <= _EPSILON:
                    way = max(way, min(0.0, room))
    mine[axis] += way
    mine[axis + 3] += way
    return way


def _slide(boxes, mine: list, vx: float, vz: float) -> tuple[float, float]:
    if abs(vx) < abs(vz):
        dz = _clip(boxes, mine, 2, vz)
        return _clip(boxes, mine, 0, vx), dz
    dx = _clip(boxes, mine, 0, vx)
    return dx, _clip(boxes, mine, 2, vz)


def in_water(mob, server) -> bool:
    from .pathfinding import WATER, type_of
    return type_of(server.get_block_at(math.floor(mob.x), math.floor(mob.y), math.floor(mob.z))) == WATER


def step_of(mob) -> float:
    """generic.step_height"""
    return 1.0 if mob.saddlebags is not None else STEP


def is_free(server, mob, x: float, y: float, z: float, margin: float = 0.0) -> bool:
    """Level.noCollision for its box at a place, smaller by ``margin`` on every side"""
    half, height = width_of(mob) / 2 - margin, float(mob.profile.get("height", 1.8))
    return not collisions(server, x - half, y + margin, z - half, x + half, y + height - margin, z + half)


def collide(server, mob, vx: float, vy: float, vz: float) -> tuple[float, float, float, bool]:
    """Entity.collide: (how far it gets on x, its new y, how far on z, whether it stands on something)"""
    half, height, step = width_of(mob) / 2, float(mob.profile.get("height", 1.8)), step_of(mob)
    x0, y0, z0 = mob.x - half, mob.y, mob.z - half
    walks = vx != 0.0 or vz != 0.0
    boxes = collisions(server, x0 + min(vx, 0.0) - 0.01, y0 + min(vy, 0.0) - 0.01, z0 + min(vz, 0.0) - 0.01,
                       x0 + 2 * half + max(vx, 0.0) + 0.01, y0 + height + max(vy, step if walks else 0.0) + 0.01,
                       z0 + 2 * half + max(vz, 0.0) + 0.01)
    mine = [x0, y0, z0, x0 + 2 * half, y0 + height, z0 + 2 * half]
    start = list(mine)
    dy = _clip(boxes, mine, 1, vy)
    dx, dz = _slide(boxes, mine, vx, vz)
    landed = vy < 0.0 and dy != vy
    if (dx != vx or dz != vz) and (landed or mob.on_ground):        # onto slabs, stairs, carpets
        raised = start
        _clip(boxes, raised, 1, step)
        sx, sz = _slide(boxes, raised, vx, vz)
        if sx * sx + sz * sz > dx * dx + dz * dz + _EPSILON:
            _clip(boxes, raised, 1, mob.y - raised[1] + min(dy, 0.0))
            dx, dz, mine, landed = sx, sz, raised, True
    return dx, mine[1], dz, landed


def move(mob, server) -> None:
    """One tick of gravity and movement with the mob's velocity."""
    place = mob.x, mob.y, mob.z
    if (mob.on_ground and mob.support is not None and mob.support[1] == place and abs(mob.vx) < 0.003 and abs(mob.vz) < 0.003 and mob.vy <= 0.0
            and server.get_block_at(*mob.support[0]) == mob.support[2] and not in_water(mob, server)):
        mob.vx = mob.vy = mob.vz = 0.0              # it stands, and what it stands on is still there
        return
    wet = mob.in_water = in_water(mob, server)
    if wet:
        mob.vy = mob.vy * 0.8 - (0.0 if mob.no_gravity else 0.005)
        if mob.mob_type not in SINKS and _rng.random() < 0.8:
            from .pathfinding import WATER, type_of
            if type_of(server.get_block_at(math.floor(mob.x), math.floor(mob.y + 0.4), math.floor(mob.z))) == WATER:
                mob.vy += 0.04                      # FloatGoal
    elif not mob.no_gravity:
        mob.vy -= 0.08
    vx, vy, vz = mob.vx, max(-3.92, min(3.92, mob.vy)), mob.vz
    walks = vx != 0.0 or vz != 0.0
    dx, new_y, dz, landed = collide(server, mob, vx, vy, vz)
    stopped = new_y != mob.y + vy
    blocked = dx != vx or dz != vz
    mob.x, mob.y, mob.z = mob.x + dx, new_y, mob.z + dz
    mob.hit_wall = blocked
    mob.on_ground = landed
    mob.vx, mob.vz = (vx if dx == vx else 0.0), (vz if dz == vz else 0.0)
    mob.vy = 0.0 if stopped else vy
    mob.support = None
    if landed:
        mob.vx *= 0.75
        mob.vz *= 0.75
        if mob.vx == 0.0 == mob.vz or not walks:
            mob.support = _support(server, mob)
    elif blocked:
        if mob.mob_type == "spider":                # LivingEntity.handleRelativeFrictionAndCalculateMovement: climbs
            mob.vy = 0.2
        elif wet:
            mob.vy = 0.3                            # out of the water onto the bank
    if blocked and landed and mob.mob_type == "spider":
        mob.vy = 0.2 + 0.08


def _support(server, mob):
    """(block under its middle, where the mob stands, state) when that block carries it"""
    x, y, z = math.floor(mob.x), math.floor(mob.y - 0.01), math.floor(mob.z)
    state = server.get_block_at(x, y, z)
    boxes = _FULL if state is None else collision_boxes(state)
    carries = any(abs(y + box[4] - mob.y) < 1.0e-5 and box[0] <= mob.x - x <= box[3] and box[2] <= mob.z - z <= box[5]
                  for box in boxes)
    return ((x, y, z), (mob.x, mob.y, mob.z), state) if carries else None
