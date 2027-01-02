"""Mobs find their way (PathFinder, WalkNodeEvaluator and GroundPathNavigation, 1.21.1).

Goals call walk() with the place to go to, on every tick; stroll() does the same for the random walks. What a path
costs is limited per tick for the whole server, so many mobs that cannot reach their target do not slow it down.
"""

from __future__ import annotations

import heapq
import json
import math
import random
from collections import deque
from functools import lru_cache
from itertools import count

from .block_shapes import _boxes_by_state
from .mob_physics import JUMP, SINKS, collisions, step_of, width_of

(BLOCKED, OPEN, WALKABLE, WALKABLE_DOOR, TRAPDOOR, POWDER_SNOW, DANGER_POWDER_SNOW, FENCE, LAVA, WATER, WATER_BORDER, RAIL,
 UNPASSABLE_RAIL, DANGER_FIRE, DAMAGE_FIRE, DANGER_OTHER, DAMAGE_OTHER, DOOR_OPEN, DOOR_WOOD_CLOSED, DOOR_IRON_CLOSED,
 BREACH, LEAVES, STICKY_HONEY, COCOA, DAMAGE_CAUTIOUS, DANGER_TRAPDOOR) = range(26)
# PathType.getMalus: what a step there costs, negative: never
COSTS = (-1, 0, 0, 0, 0, -1, 0, -1, -1, 8, 8, 0, -1, 8, 16, 8, -1, 0, -1, -1, 4, -1, 8, 0, 0, 0)
_ANIMAL = {DANGER_FIRE: 16, DAMAGE_FIRE: -1}
_OWN_COSTS = {"chicken": _ANIMAL | {WATER: 0}, "enderman": {WATER: -1}, "wolf": _ANIMAL | {DANGER_POWDER_SNOW: -1},
              "goat": _ANIMAL | {DANGER_POWDER_SNOW: -1}, "fox": _ANIMAL | {DANGER_OTHER: 0, DAMAGE_OTHER: 0},
              "parrot": {DANGER_FIRE: -1, DAMAGE_FIRE: -1, COCOA: -1}}
# getPathTypeStatic: what the block below makes of an open one
_ABOVE = {OPEN: OPEN, WATER: OPEN, LAVA: OPEN, WALKABLE: OPEN, DAMAGE_FIRE: DAMAGE_FIRE, DAMAGE_OTHER: DAMAGE_OTHER,
          STICKY_HONEY: STICKY_HONEY, POWDER_SNOW: DANGER_POWDER_SNOW, DAMAGE_CAUTIOUS: DAMAGE_CAUTIOUS,
          TRAPDOOR: DANGER_TRAPDOOR}
_NEAR = {DAMAGE_OTHER: DANGER_OTHER, DAMAGE_FIRE: DANGER_FIRE, LAVA: DANGER_FIRE, WATER: WATER_BORDER,
         DAMAGE_CAUTIOUS: DAMAGE_CAUTIOUS}
_AROUND = tuple((x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if x or z)
_SIDES = ((0, 1), (-1, 0), (0, -1), (1, 0))         # Direction.Plane.HORIZONTAL; the next one is the clockwise one
_PARTIAL = (FENCE, DOOR_WOOD_CLOSED, DOOR_IRON_CLOSED)
NODES_PER_TICK = 150                                # for all mobs together
VIEW_TICKS = 10                                     # mobs look for a new way every 4 to 10 ticks
_rng = random.Random()


@lru_cache(maxsize=1)
def _types() -> list[int]:
    """world/data/path_types.json (tools/gen_path_types.py), one entry per state"""
    from pathlib import Path
    from .chunk_io import _find_blocks_json
    data = json.loads((Path(__file__).resolve().parent / "data" / "path_types.json").read_text(encoding="utf-8"))["blocks"]
    with open(_find_blocks_json(), "r", encoding="utf-8") as f:
        blocks = json.load(f)
    out = [BLOCKED] * (max(b["maxStateId"] for b in blocks) + 1)
    for block in blocks:
        value, first, last = data[block["name"]], block["minStateId"], block["maxStateId"] + 1
        out[first:last] = value if isinstance(value, list) else [value] * (last - first)
    return out


def type_of(state: int | None) -> int:
    return BLOCKED if state is None else _types()[state]


class View:
    """What the searches read from the world, for a few ticks, and the searches that wait for their turn."""

    def __init__(self, server, since: int = 0, queue: deque | None = None):
        self.server, self.left, self.since, self.stamp = server, NODES_PER_TICK, since, since
        self.queue = deque() if queue is None else queue        # _Search objects, first come, first served
        self._raw: dict = {}
        self._walk: dict = {}
        self._tops: dict = {}
        self.air: dict = {}                         # world/flying.py

    def raw(self, x: int, y: int, z: int) -> int:
        """getPathTypeFromState"""
        key = x, y, z
        found = self._raw.get(key)
        if found is None:
            state = self.server.get_block_at(x, y, z)
            found = self._raw[key] = type_of(state) if state is not None or y < 320 else OPEN
        return found

    def walk(self, x: int, y: int, z: int) -> int:
        """getPathTypeStatic"""
        key = x, y, z
        found = self._walk.get(key)
        if found is None:
            found = self.raw(x, y, z)
            if found == OPEN and y > -64:
                found = _ABOVE.get(self.raw(x, y - 1, z), -1)
                if found < 0:
                    found = WALKABLE
                    for dx, dy, dz in _AROUND:      # checkNeighbourBlocks
                        near = self.raw(x + dx, y + dy, z + dz)
                        if near in _NEAR:
                            found = _NEAR[near]
                            break
            self._walk[key] = found
        return found

    def floor(self, x: int, y: int, z: int) -> float:
        """getFloorLevel: the height on which something stands in this block"""
        key = x, y - 1, z
        top = self._tops.get(key)
        if top is None:
            state = self.server.get_block_at(*key)
            boxes = _boxes_by_state()[state] if state is not None else None
            top = self._tops[key] = y if boxes is None else y - 1 + max((box[4] for box in boxes), default=0.0)
        return top


def view_of(server) -> View:
    """One View for all mobs"""
    manager = getattr(server, "entity_manager", None)
    stamp = getattr(manager, "tick_stamp", None)
    if stamp is None:
        return View(server)
    view = getattr(manager, "path_view", None)
    if view is None or not 0 <= stamp - view.since < VIEW_TICKS:
        view = manager.path_view = View(server, stamp, None if view is None else view.queue)
    elif view.stamp != stamp:
        view.stamp, view.left = stamp, NODES_PER_TICK
    return view


class _Node:
    __slots__ = ("x", "y", "z", "type", "cost", "g", "f", "walked", "came_from", "closed", "done")

    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z
        self.type, self.cost = BLOCKED, 0.0
        self.g = self.f = self.walked = 0.0
        self.came_from, self.closed, self.done = None, False, False

    def distance(self, x, y, z) -> float:
        return math.sqrt((self.x - x) ** 2 + (self.y - y) ** 2 + (self.z - z) ** 2)


class _Search:
    """WalkNodeEvaluator for one mob"""

    def __init__(self, view: View, mob):
        self.view, self.mob = view, mob
        self.width, self.height = width_of(mob), float(mob.profile.get("height", 1.8))
        self.wide, self.high = math.floor(self.width + 1.0), math.floor(self.height + 1.0)
        self.floats = mob.mob_type not in SINKS
        own = _OWN_COSTS.get(mob.mob_type, _ANIMAL if mob.animal is not None else None)
        if mob.follows:                             # FollowOwnerGoal
            own = own | {WATER: 0}
        self.costs = COSTS if own is None else tuple(own.get(k, cost) for k, cost in enumerate(COSTS))
        self.found = self.steps = self.goal = None
        self.nodes: dict = {}
        self.known: dict = {}
        at = self.at = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
        self.on_rail = view.raw(*at) == RAIL or view.raw(at[0], at[1] - 1, at[2]) == RAIL
        self.drop = _max_fall(mob, view.server)

    def node(self, x, y, z) -> _Node:
        found = self.nodes.get((x, y, z))
        if found is None:
            found = self.nodes[x, y, z] = _Node(x, y, z)
        return found

    def type(self, x, y, z) -> int:
        """getPathTypeOfMob: the worst block the mob would touch"""
        found = self.known.get((x, y, z))
        if found is None:
            found = self.known[x, y, z] = self._type(x, y, z)
        return found

    def walker(self):
        return self.view.walk

    def _type(self, x, y, z) -> int:
        walk, types, costs = self.walker(), [], self.costs
        for dx in range(self.wide):
            for dy in range(self.high):
                for dz in range(self.wide):
                    kind = walk(x + dx, y + dy, z + dz)
                    if kind == RAIL and not self.on_rail:
                        kind = UNPASSABLE_RAIL
                    if kind not in types:
                        types.append(kind)
        for kind in (FENCE, UNPASSABLE_RAIL):
            if kind in types:
                return kind
        worst = BLOCKED
        for kind in sorted(types):
            if costs[kind] < 0:
                return kind
            if costs[kind] >= costs[worst]:
                worst = kind
        if self.wide <= 1 and worst != OPEN and costs[worst] == 0 and walk(x, y, z) == OPEN:
            return OPEN
        return worst

    def floor(self, x, y, z) -> float:
        return y + 0.5 if self.floats and self.view.raw(x, y, z) == WATER else self.view.floor(x, y, z)

    def start(self) -> _Node:
        mob, view = self.mob, self.view
        x, y, z = self.at
        if self.floats and view.raw(x, y, z) == WATER:
            while view.raw(x, y + 1, z) == WATER:
                y += 1
        elif mob.on_ground:
            y = math.floor(mob.y + 0.5)
        else:
            while y > -64 and view.raw(x, y - 1, z) in (OPEN, WATER):
                y -= 1
        half = self.width / 2
        for cx, cz in ((x, z), *((math.floor(mob.x + a), math.floor(mob.z + b)) for a in (-half, half)
                                 for b in (-half, half))):
            kind = self.type(cx, y, cz)
            if kind != OPEN and self.costs[kind] >= 0:
                break
        else:
            cx, cz = x, z
        node = self.node(cx, y, cz)
        node.type = self.type(cx, y, cz)
        node.cost = self.costs[node.type]
        return node

    def neighbours(self, at: _Node) -> list:
        x, y, z = at.x, at.y, at.z
        here = self.type(x, y, z)
        up = 1 if self.costs[self.type(x, y + 1, z)] >= 0 and here != STICKY_HONEY else 0
        floor, sides, found = self.floor(x, y, z), [], []
        for dx, dz in _SIDES:
            node = self.accept(x + dx, y, z + dz, up, floor, dx, dz, here)
            sides.append(node)
            if node is not None and not node.closed and (node.cost >= 0 or at.cost < 0):
                found.append(node)
        for k, (dx, dz) in enumerate(_SIDES):
            first, second = sides[k], sides[(k + 1) % 4]
            if not self.diagonal(at, first, second):
                continue
            ex, ez = _SIDES[(k + 1) % 4]
            node = self.accept(x + dx + ex, y, z + dz + ez, up, floor, dx, dz, here)
            if node is not None and not node.closed and node.type != WALKABLE_DOOR and node.cost >= 0:
                found.append(node)
        return found

    def diagonal(self, at, first, second) -> bool:
        if first is None or second is None or first.y > at.y or second.y > at.y:
            return False
        if first.type == WALKABLE_DOOR or second.type == WALKABLE_DOOR:
            return False
        between_posts = first.type == FENCE and second.type == FENCE and self.width < 0.5
        return all(node.y < at.y or node.cost >= 0 or between_posts for node in (first, second))

    def accept(self, x, y, z, up, floor, dx, dz, came_from) -> _Node | None:
        """findAcceptedNode"""
        if self.floor(x, y, z) - floor > 1.125:
            return None
        kind = self.type(x, y, z)
        cost, node = self.costs[kind], None
        if cost >= 0:
            node = self.reach(x, y, z, kind, cost)
            if came_from in _PARTIAL and not self.free_way(node):
                node = None
        if kind == WALKABLE or (kind == WATER and self.floats):
            return node
        if (node is None or node.cost < 0) and up > 0 and kind not in (FENCE, UNPASSABLE_RAIL, TRAPDOOR, POWDER_SNOW):
            return self.jump_on(x, y, z, up, floor, dx, dz, came_from)
        if kind == WATER:                           # it walks on the ground below the water
            while y > -63:
                y -= 1
                if self.type(x, y, z) != WATER:
                    break
                node = self.reach(x, y, z, WATER, self.costs[WATER])
            return node
        if kind == OPEN:
            return self.fall(x, y, z)
        if kind in _PARTIAL and node is None:
            node = self.node(x, y, z)
            node.closed, node.type, node.cost = True, kind, COSTS[kind]
        return node

    def reach(self, x, y, z, kind, cost) -> _Node:
        node = self.node(x, y, z)
        node.type, node.cost = kind, max(node.cost, cost)
        return node

    def jump_on(self, x, y, z, up, floor, dx, dz, came_from) -> _Node | None:
        node = self.accept(x, y + 1, z, up - 1, floor, dx, dz, came_from)
        if node is None or self.width >= 1.0 or node.type not in (OPEN, WALKABLE):
            return node
        half, cx, cz = self.width / 2, x - dx + 0.5, z - dz + 0.5           # is there room to jump up?
        low = self.floor(x - dx, y + 1, z - dz) + 0.001
        high = self.height + self.floor(node.x, node.y, node.z) - 0.002
        return None if collisions(self.view.server, cx - half, low, cz - half, cx + half, high, cz + half) else node

    def fall(self, x, y, z) -> _Node:
        for below in range(y - 1, max(-65, y - self.drop - 1), -1):
            kind = self.type(x, below, z)
            if kind != OPEN:
                cost = self.costs[kind]
                return self.reach(x, below, z, kind, cost) if cost >= 0 else self.reach_blocked(x, below, z)
        return self.reach_blocked(x, y - self.drop - 1, z)

    def reach_blocked(self, x, y, z) -> _Node:
        node = self.node(x, y, z)
        node.type, node.cost = BLOCKED, -1
        return node

    def free_way(self, node) -> bool:
        """canReachWithoutCollision"""
        mob, half = self.mob, self.width / 2
        way = node.x + half - mob.x, node.y + self.height / 2 - mob.y, node.z + half - mob.z
        steps = math.ceil(math.sqrt(sum(v * v for v in way)) / ((2 * self.width + self.height) / 3))
        for k in range(1, steps + 1):
            x, y, z = (v + w * k / steps for v, w in zip((mob.x, mob.y, mob.z), way))
            if collisions(self.view.server, x - half, y, z - half, x + half, y + self.height, z + half):
                return False
        return True

    def find(self, goal: tuple[int, int, int], reach: int, far: float):
        """PathFinder.findPath, one node per step; in the end self.found is (nodes, whether the last one is at the
        goal)"""
        start, numbers = self.start(), count()
        best, best_distance = start, start.distance(*goal)
        start.f = best_distance
        heap, visited, limit = [(start.f, 0, start)], 0, int(far * 16)
        reached = False
        while heap:
            _, _, node = heapq.heappop(heap)
            if node.done:
                continue                            # an older entry: a shorter way was found since
            visited += 1
            if visited >= limit:
                break
            node.done = node.closed = True
            yield
            if abs(node.x - goal[0]) + abs(node.y - goal[1]) + abs(node.z - goal[2]) <= reach:
                best, reached = node, True
                break
            if node.distance(start.x, start.y, start.z) >= far:
                continue
            for near in self.neighbours(node):
                step = node.distance(near.x, near.y, near.z)
                near.walked = node.walked + step
                g = node.g + step + near.cost
                if near.walked < far and (near.f == 0.0 or g < near.g):
                    near.came_from, near.g = node, g
                    distance = near.distance(*goal)
                    if distance < best_distance:
                        best, best_distance = near, distance
                    near.f = g + distance * 1.5
                    heapq.heappush(heap, (near.f, next(numbers) + 1, near))
        nodes = [best]
        while nodes[-1].came_from is not None:
            nodes.append(nodes[-1].came_from)
        self.found = nodes[::-1], reached

    def flood(self, far: float):
        """Every place within this distance that it can walk to, one node per step; in the end in self.found"""
        start = self.start()
        start.closed, todo = True, deque((start,))
        places = {(start.x, start.y, start.z)}
        while todo:
            node = todo.popleft()
            yield
            for near in self.neighbours(node):
                if not near.closed and near.distance(start.x, start.y, start.z) < far:
                    near.closed = True
                    places.add((near.x, near.y, near.z))
                    todo.append(near)
        self.found = places

    def points(self, nodes) -> list[tuple]:
        """Path.getEntityPosAtNode of each: (x, y, z, height of the ground, cost)"""
        middle = math.floor(self.width + 1.0) * 0.5
        return [(n.x + middle, n.y, n.z + middle, self.ground(n), n.cost) for n in nodes]

    def ground(self, node) -> float:
        """PathNavigation.getGroundY"""
        return node.y if self.view.raw(node.x, node.y - 1, node.z) == OPEN else self.floor(node.x, node.y, node.z)

    def straight(self, x: float, y: float, z: float) -> bool:
        """Nothing in the way, no step and no danger on the straight line: no search is needed then."""
        mob, half = self.mob, self.width / 2
        level = math.floor(mob.y + 0.5)
        if not mob.on_ground or math.floor(y + 0.5) != level:
            return False
        length = math.hypot(x - mob.x, z - mob.z)
        steps, seen = max(1, math.ceil(length * 2)), set()
        ground, walk, raw = None, self.view.walk, self.view.raw
        for k in range(steps + 1):
            px, pz = mob.x + (x - mob.x) * k / steps, mob.z + (z - mob.z) * k / steps
            for cx in range(math.floor(px - half), math.floor(px + half) + 1):
                for cz in range(math.floor(pz - half), math.floor(pz + half) + 1):
                    if (cx, cz) in seen:
                        continue
                    seen.add((cx, cz))
                    if walk(cx, level, cz) != WALKABLE or any(raw(cx, level + up, cz) != OPEN for up in range(1, self.high)):
                        return False
                    height = self.view.floor(cx, level, cz)
                    if ground is None:
                        ground = height
                    elif height != ground:
                        return False
        return True


def _max_fall(mob, server) -> int:
    """Mob.getMaxFallDistance: how far down it goes on its way; further when it has a target and is healthy"""
    if mob.target_username is None and mob.prey is None:
        return 3
    if mob.mob_type == "creeper":
        return 3 + int(mob.health - 1.0)
    name = str((getattr(server, "config", None) or {}).get("difficulty", "normal")).lower()
    more = int(mob.health - mob.max_health * 0.33) - (3 - {"peaceful": 0, "easy": 1, "hard": 3}.get(name, 2)) * 4
    return 3 + max(0, more)


# ---------------------------------------------------------------- following a path

class Navigation:
    """PathNavigation: the path of one mob and how far it is"""
    __slots__ = ("points", "index", "goal", "reached", "wait", "jumping", "pushing", "search", "stroll_to", "check_at", "check_from")

    def __init__(self):
        self.jumping = False
        self.stop()

    def stop(self) -> None:
        self.points, self.index, self.goal, self.reached, self.wait = [], 0, None, False, 0
        self.search = None                          # a search that goes on in the next tick
        self.pushing = 0                            # ticks against a wall
        self.stroll_to, self.check_at, self.check_from = None, None, None

    @property
    def done(self) -> bool:
        return self.index >= len(self.points)


def settle(view: View, x: int, y: int, z: int) -> int:
    """GroundPathNavigation.createPath: from the air down to the ground, out of a solid block up into the open"""
    if view.raw(x, y, z) in (OPEN, WATER):
        while y > -64 and view.raw(x, y - 1, z) == OPEN:
            y -= 1
    else:
        while y < 319 and view.raw(x, y, z) == BLOCKED:
            y += 1
    return y


def plan(mob, server, x: float, y: float, z: float, reach: int = 0) -> bool | None:
    """A new path to this place, True if it gets there. None: ask again in the next tick; it waits for its turn, or
    it cannot start from here."""
    nav, view = mob.nav, view_of(server)
    if nav.search is None and not (mob.on_ground or mob.in_water or mob.flight is not None):               # canUpdatePath
        return None
    if nav.search is None:
        if mob.flight is not None:
            from .flying import FlySearch
            search = FlySearch(view, mob)
        else:
            search = _Search(view, mob)
        if search.straight(x, y, z):
            nav.goal, nav.index, nav.check_at = (x, y, z), 0, None
            nav.points, nav.reached = [(x, y, z, y, 0)], True
            return True
        bx, bz = math.floor(x), math.floor(z)
        far = float(mob.profile.get("follow_range", 16.0))
        goal = bx, math.floor(y) if mob.flight is not None else settle(view, bx, math.floor(y), bz), bz
        search.steps, search.goal = search.find(goal, reach, far), (x, y, z)
        nav.search = search
        view.queue.append(search)
    search = nav.search
    _run_queue(view)
    if search.found is None:
        return None
    nodes, nav.reached = search.found
    nav.goal, nav.check_at, nav.search = search.goal, None, None
    nav.points = search.points(nodes)
    _skip_start(mob, nav)
    return nav.reached


def reachable(mob, server, far: float) -> set | None:
    """All places within this distance that it can walk to. None: ask again in the next tick"""
    nav, view = mob.nav, view_of(server)
    if nav.search is None:
        nav.search = _Search(view, mob)
        nav.search.steps = nav.search.flood(far)
        view.queue.append(nav.search)
    search = nav.search
    _run_queue(view)
    if search.found is not None:
        nav.search = None
    return search.found


def _run_queue(view: View) -> None:
    queue = view.queue
    while queue and view.left > 0:
        search = queue[0]
        if not search.mob.alive or search.mob.nav.search is not search:
            queue.popleft()                         # nobody wants it any more
            continue
        search.view = view
        for _ in search.steps:
            view.left -= 1
            if view.left <= 0:
                break
        if search.found is not None:
            queue.popleft()
            search.steps = None                     # the generator holds the search: no garbage for the collector


def _skip_start(mob, nav) -> None:
    """It went on while the search took some ticks: not back to where that began."""
    near = min(range(min(len(nav.points), 6)), key=lambda k: sum((a - b) ** 2 for a, b in zip(
        nav.points[k], (mob.x, mob.y, mob.z))), default=0)
    nav.index = near


def walk(mob, server, x: float, y: float, z: float, speed: float, reach: int = 0, may_plan: bool = True) -> bool:
    """One tick on the way to a place that may move. False: it is there, or there is no way any closer."""
    nav = mob.nav
    if nav.stroll_to is not None:
        nav.stop()
    nav.wait -= 1
    nav.pushing = nav.pushing + 1 if mob.hit_wall and mob.on_ground else 0
    shut = nav.pushing > 5                          # the blocks on the way changed: recomputePath
    if nav.goal is None or (nav.wait <= 0 and (may_plan or shut)):
        gx, gy, gz = nav.goal or (math.inf,) * 3
        if (nav.search is not None or (x - gx) ** 2 + (y - gy) ** 2 + (z - gz) ** 2 >= 1.0 or (nav.done and not nav.reached)
                or shut or _rng.random() < 0.05):
            found = plan(mob, server, x, y, z, reach)
            if found is not None:                   # MeleeAttackGoal.tick
                distance = mob.distance_squared_to(x, y, z)
                nav.wait = 4 + _rng.randrange(7) + (10 if distance > 1024.0 else 5 if distance > 256.0 else 0)
                nav.wait += 0 if found else 15
    return follow(mob, speed)


def follow(mob, speed: float) -> bool:
    """PathNavigation.tick and MoveControl.tick"""
    if mob.flight is not None:
        from .flying import follow as fly
        return fly(mob, speed)
    nav = mob.nav
    _advance(mob, nav)
    if mob.on_ground:
        nav.jumping = False
    elif not nav.jumping and not mob.in_water:      # falls, or was pushed
        mob.vx *= 0.91
        mob.vz *= 0.91
        return not nav.done
    if nav.done:
        mob.vx = mob.vz = 0.0
        return False
    if nav.check_at is None or mob.age_ticks - nav.check_at > 100:          # doStuckDetection
        if nav.check_at is not None and mob.distance_squared_to(*nav.check_from) < (min(speed, 0.1) * 25.0) ** 2:
            nav.points, nav.index, nav.reached, nav.wait, nav.search = [], 0, False, 20, None
            mob.vx = mob.vz = 0.0
            return False
        nav.check_at, nav.check_from = mob.age_ticks, (mob.x, mob.y, mob.z)
    x, _, z, ground, _ = nav.points[nav.index]
    dx, dz = x - mob.x, z - mob.z
    distance = math.hypot(dx, dz)
    if distance < 1.0e-4:
        mob.vx = mob.vz = 0.0
    elif mob.mob_type == "rabbit" and not mob.in_water:
        from .rabbit import hop
        mob.yaw = math.degrees(math.atan2(-dx, dz))
        hop(mob, dx / distance, dz / distance, speed, ground - mob.y)
        return True
    else:
        pace = min(distance, speed * (0.2 if mob.in_water else 1.0))
        mob.vx, mob.vz = dx / distance * pace, dz / distance * pace
        mob.yaw = math.degrees(math.atan2(-dx, dz))
    if mob.on_ground and ground - mob.y > step_of(mob) and distance < math.sqrt(max(1.0, width_of(mob))):
        mob.vy, nav.jumping, mob.support = JUMP, True, None
    return True


def _advance(mob, nav) -> None:
    """followThePath"""
    width = width_of(mob)
    near = width / 2 if width > 0.75 else 0.75 - width / 2
    while nav.index < len(nav.points):
        x, y, z, ground, cost = nav.points[nav.index]
        there = abs(mob.x - x) < near and abs(mob.z - z) < near and abs(mob.y - y) < 1.0
        if not there and not (cost == 0 and _past(mob, nav)):
            break
        nav.index += 1


def _past(mob, nav) -> bool:
    """shouldTargetNextNodeInDirection: the next but one is nearer, and this one lies behind"""
    if nav.index + 1 >= len(nav.points):
        return False
    (x, y, z, _, _), (nx, ny, nz, _, _) = nav.points[nav.index:nav.index + 2]
    first = x - mob.x, y - mob.y, z - mob.z
    second = nx - mob.x, ny - mob.y, nz - mob.z
    length, further = (sum(v * v for v in way) for way in (first, second))
    if length >= 4.0 or (further >= length and length >= 0.5):
        return False
    return sum(a * b for a, b in zip(first, second)) < 0.0


def stroll(mob, server) -> None:
    """RandomStrollGoal with the place that the AI picked: another one near by when it cannot stand there"""
    nav = mob.nav
    if mob.target_x is None:
        nav.stop()
        return
    if nav.stroll_to != (mob.target_x, mob.target_z):
        view = view_of(server)
        for attempt in range(3):
            if attempt:
                angle, radius = _rng.random() * math.tau, 4.0 + _rng.random() * 6.0
                mob.target_x, mob.target_z = mob.x + math.cos(angle) * radius, mob.z + math.sin(angle) * radius
            x, z = math.floor(mob.target_x), math.floor(mob.target_z)
            y = settle(view, x, math.floor(mob.y + 0.5), z)
            search = _Search(view, mob)
            kind = search.type(x, y, z)
            if abs(y - mob.y) > 7.5 or kind == OPEN or search.costs[kind] != 0:
                continue
            if plan(mob, server, mob.target_x, y, mob.target_z) is None:
                mob.vx = mob.vz = 0.0               # its turn comes
                return
            if len(nav.points) > 1 or nav.reached:
                mob.target_x, mob.target_z = nav.points[-1][0], nav.points[-1][2]
                break
        else:
            mob.target_x = None
        nav.stroll_to = None if mob.target_x is None else (mob.target_x, mob.target_z)
    if mob.target_x is None or not follow(mob, min(0.2, float(mob.profile.get("speed", 0.05)) * mob.profile.get("stroll", 1.0))):
        mob.target_x = mob.target_y = mob.target_z = None
        nav.stop()
