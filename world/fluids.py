# ============================================================
# PyMC - Fluid System
# Water and lava flow (vanilla 1.21.1 rules)
# ============================================================

"""
Port of the vanilla 1.21.1 fluids: FlowingFluid, WaterFluid, LavaFluid and the
update hooks of LiquidBlock and the waterlogged blocks.

A fluid only moves in a scheduled fluid tick. Ticks are scheduled when a fluid
is placed or a block next to it changes; ``blocks_changed`` is called for every
block change (world/editing.py and both redstone engines).

Not done: lava setting fire to blocks around it (LavaFluid.randomTick), bubble
columns, and two partial faces (a bottom slab against a top slab) together
closing the way between two blocks.
"""

from __future__ import annotations

import heapq
import json
import logging
import os
from functools import lru_cache
from itertools import chain

from . import block_index
from .blocks import AIR
from .chunk_io import BLOCK_KEY_TO_STATE_ID, BLOCK_NAME_TO_DEFAULT_STATE, STATE_ID_TO_BLOCK

logger = logging.getLogger("PyMC.流体")

MIN_Y = -64
MAX_Y = 319

# fluid types (net.minecraft.world.level.material.Fluids)
EMPTY, WATER, FLOWING_WATER, LAVA, FLOWING_LAVA = range(5)
TYPE_NAMES = ("minecraft:empty", "minecraft:water", "minecraft:flowing_water", "minecraft:lava",
              "minecraft:flowing_lava")

MAX_TICKS_PER_GAME_TICK = 65536         # ServerLevel.tick
LEVEL_EVENT_LAVA_FIZZ = 1501

# Direction.values(): bit index in the face masks, then the offset
DOWN, UP, NORTH, SOUTH, WEST, EAST = range(6)
OFFSET = ((0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1), (-1, 0, 0), (1, 0, 0))
OPPOSITE = (UP, DOWN, SOUTH, NORTH, EAST, WEST)
HORIZONTAL = (NORTH, EAST, SOUTH, WEST)                 # Direction.Plane.HORIZONTAL

_ALWAYS_WATER = {"minecraft:kelp", "minecraft:kelp_plant", "minecraft:seagrass", "minecraft:tall_seagrass",
                 "minecraft:bubble_column"}
# FlowingFluid.canHoldFluid
_NEVER_HOLDS = {"minecraft:ladder", "minecraft:sugar_cane", "minecraft:bubble_column", "minecraft:nether_portal",
                "minecraft:end_portal", "minecraft:end_gateway", "minecraft:structure_void"}


class _Tables:
    """What the fluid code reads of a block state, one byte per state."""

    def __init__(self):
        from .rs.blocks import PF_SOLID, face_masks, plant_flags
        flags = plant_flags()
        size = len(flags)
        self.type = bytearray(size)             # fluid type of getFluidState
        self.amount = bytearray(size)           # FluidState.getAmount, 8 = full
        self.falling = bytearray(size)
        self.liquid = bytearray(size)           # LiquidBlock
        self.solid = bytearray(size)            # BlockState.isSolid
        self.faces = bytearray(face_masks())    # full collision faces
        self.holds = bytearray(size)            # canHoldFluid for a flowing fluid
        self.container = bytearray(size)        # LiquidBlockContainer
        self.waterlogged: dict[int, int] = {}   # placeLiquid: dry state -> waterlogged state
        self.air = {BLOCK_NAME_TO_DEFAULT_STATE[f"minecraft:{name}"] for name in ("air", "cave_air", "void_air")}
        for state in range(size):
            name, props = STATE_ID_TO_BLOCK.get(state, ("minecraft:air", {}))
            self.solid[state] = bool(flags[state] & PF_SOLID)
            if name in ("minecraft:water", "minecraft:lava"):
                level = int(props.get("level", 0))
                source = WATER if name == "minecraft:water" else LAVA
                self.liquid[state] = 1
                self.type[state] = source if level == 0 else source + 1
                self.amount[state] = 8 if level in (0, 8) or level > 8 else 8 - level
                self.falling[state] = level >= 8
            elif name in _ALWAYS_WATER or props.get("waterlogged") == "true":
                self.type[state], self.amount[state] = WATER, 8
            if name.endswith("_leaves"):
                self.faces[state] = 63          # a full collision box, though nothing can stand on its support shape
            if "waterlogged" in props:
                self.container[state] = 1
                if props["waterlogged"] == "false" and props.get("type") != "double":
                    wet = {**props, "waterlogged": "true"}
                    if "lit" in wet:                # CampfireBlock / AbstractCandleBlock.placeLiquid put it out
                        wet["lit"] = "false"
                    wet = tuple(sorted(wet.items()))
                    self.waterlogged[state] = BLOCK_KEY_TO_STATE_ID[(name, wet)]
            elif name in _ALWAYS_WATER and name != "minecraft:bubble_column":
                self.container[state] = 1       # LiquidBlockContainer.canPlaceLiquid is false
            else:
                blocks_motion = self.solid[state] and name not in ("minecraft:cobweb", "minecraft:bamboo_sapling")
                self.holds[state] = not (blocks_motion or name in _NEVER_HOLDS or name.endswith("_door")
                                         or name.endswith("_sign"))
        self.liquid_states = frozenset(s for s in range(size) if self.liquid[s])
        self.open_states = frozenset(s for s in range(size) if self.holds[s] and not self.liquid[s])


@lru_cache(maxsize=1)
def tables() -> _Tables:
    return _Tables()


@lru_cache(maxsize=None)
def legacy_block(fluid: int, amount: int, falling: bool) -> int:
    """FlowingFluid.createLegacyBlock: the block state of a fluid state."""
    if fluid == EMPTY:
        return AIR
    if fluid in (WATER, LAVA):
        level = 0
    else:
        level = 8 - amount + (8 if falling else 0)
    name = "minecraft:water" if fluid <= FLOWING_WATER else "minecraft:lava"
    return BLOCK_KEY_TO_STATE_ID[(name, (("level", str(level)),))]


def _same(a: int, b: int) -> bool:
    """Fluid.isSame: both water or both lava."""
    return a != EMPTY and b != EMPTY and (a <= FLOWING_WATER) == (b <= FLOWING_WATER)


NO_FLUID = (EMPTY, 0, False)


class FluidSystem:
    TICKS_FILE = "pymc_fluid_ticks.json"

    def __init__(self, server):
        self.server = server
        self.t = tables()
        self.tick_count = 0
        self.ultra_warm = False                 # DimensionType.ultraWarm (the Nether)
        self._heap: list = []                   # (due tick, order, pos, fluid type)
        self._scheduled: set = set()            # LevelChunkTicks.ticksPerPosition
        self._order = 0
        self._stone = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:stone"]
        self._dirty: dict = {}
        self.changes: dict = {}                 # changed positions, to send to the players
        self.effects: list = []                 # (kind, payload) for MinecraftServer._redstone_effect
        self._load()

    # ------------------------------------------------------------- the level

    def _chunk(self, cx: int, cz: int):
        return self._dirty.get((cx, cz)) or self.server.world_storage.load_generated_chunk(cx, cz)

    def get(self, pos) -> int:
        """Level.getBlockState. A chunk that does not exist yet counts as stone: nothing flows into it."""
        x, y, z = pos
        if y < MIN_Y or y > MAX_Y:
            return AIR
        chunk = self._chunk(x >> 4, z >> 4)
        if chunk is None:
            return self._stone
        return int(chunk[y + 64][z & 15][x & 15])

    def set_block(self, pos, state: int, flags: int = 3) -> bool:
        """Level.setBlock: the redstone engine runs the updates of the other blocks."""
        x, y, z = pos
        if y < MIN_Y or y > MAX_Y:
            return False
        key = (x >> 4, z >> 4)
        chunk = self._chunk(*key)
        if chunk is None:
            return False
        row = chunk[y + 64][z & 15]
        old = int(row[x & 15])
        if old == state:
            return False
        row[x & 15] = state
        self._dirty[key] = chunk
        self.changes[pos] = None
        block_index.changed(self.server, ((x, y, z, state),))
        engine = getattr(self.server, "redstone_engine", None)
        if engine is not None:
            engine.on_block_change(x, y, z, old, state, by_player=False, flags=flags)
        self.blocks_changed((pos,))
        return True

    def _flush(self):
        """Save the chunks changed in this tick, each once."""
        if not self._dirty:
            return
        dirty, self._dirty = self._dirty, {}
        for (cx, cz), chunk in dirty.items():
            self.server.world_storage.save_generated_chunk(cx, cz, chunk)

    def _rule(self, name: str, default: bool) -> bool:
        rules = getattr(self.server, "gamerules", None)
        return default if rules is None else bool(rules.get(name, default))

    # ------------------------------------------------------------ scheduling

    def _tick_delay(self, fluid: int) -> int:
        if fluid <= FLOWING_WATER:
            return 5
        return 10 if self.ultra_warm else 30

    def schedule(self, pos, fluid: int, delay: int | None = None):
        """LevelTicks.schedule: one pending tick per position and fluid type, the first one counts."""
        key = (pos, fluid)
        if key in self._scheduled:
            return
        self._scheduled.add(key)
        self._order += 1
        due = self.tick_count + (self._tick_delay(fluid) if delay is None else delay)
        heapq.heappush(self._heap, (due, self._order, pos, fluid))

    def blocks_changed(self, positions):
        """The blocks at these positions changed: LiquidBlock.onPlace there, neighborChanged and
        updateShape of the liquids and waterlogged blocks around them."""
        liquid, fluid_type = self.t.liquid, self.t.type
        for pos in positions:
            pos = tuple(pos)
            state = self.get(pos)
            if liquid[state]:
                self._liquid_updated(pos, state)
            x, y, z = pos
            for dx, dy, dz in OFFSET:
                near = (x + dx, y + dy, z + dz)
                state = self.get(near)
                if liquid[state]:
                    self._liquid_updated(near, state)
                elif fluid_type[state]:
                    self.schedule(near, WATER)

    def _liquid_updated(self, pos, state: int):
        """LiquidBlock: shouldSpreadLiquid, then a fluid tick."""
        fluid = self.t.type[state]
        if fluid >= LAVA:
            x, y, z = pos
            on_soul_soil = self._name((x, y - 1, z)) == "minecraft:soul_soil"
            for direction in (UP, NORTH, SOUTH, WEST, EAST):
                near = self._rel(pos, direction)
                if self.t.type[self.get(near)] in (WATER, FLOWING_WATER):
                    self._harden(pos, "obsidian" if fluid == LAVA else "cobblestone")
                    return
                if on_soul_soil and self._name(near) == "minecraft:blue_ice":
                    self._harden(pos, "basalt")
                    return
        self.schedule(pos, fluid)

    def _harden(self, pos, name: str):
        self.set_block(pos, BLOCK_NAME_TO_DEFAULT_STATE["minecraft:" + name])
        self._fizz(pos)

    def _fizz(self, pos):
        self.effects.append(("level_event", {"pos": pos, "event": LEVEL_EVENT_LAVA_FIZZ}))

    def _name(self, pos) -> str:
        return STATE_ID_TO_BLOCK.get(self.get(pos), ("minecraft:air", {}))[0]

    @staticmethod
    def _rel(pos, direction: int):
        dx, dy, dz = OFFSET[direction]
        return (pos[0] + dx, pos[1] + dy, pos[2] + dz)

    # ------------------------------------------------------------------ tick

    def begin_tick(self):
        """The game time goes on (before the redstone tick, which may schedule fluid ticks)."""
        self.tick_count += 1

    def tick(self):
        """LevelTicks.tick for the fluids."""
        self._check_new_chunk()
        heap = self._heap
        due = []
        while heap and heap[0][0] <= self.tick_count and len(due) < MAX_TICKS_PER_GAME_TICK:
            _, _, pos, fluid = heapq.heappop(heap)
            due.append((pos, fluid))
        try:
            for pos, fluid in due:
                self._scheduled.discard((pos, fluid))
                state = self.get(pos)
                if self.t.type[state] == fluid:         # ServerLevel.tickFluid
                    self._tick_fluid(pos, state)
        finally:
            self._flush()

    def _tick_fluid(self, pos, state: int):
        """FlowingFluid.tick"""
        t = self.t
        fluid = (t.type[state], t.amount[state], bool(t.falling[state]))
        if fluid[0] in (FLOWING_WATER, FLOWING_LAVA):
            new = self._new_liquid(pos, state, fluid[0])
            if new[0] == EMPTY:
                self.set_block(pos, AIR)
                return
            if new != fluid:
                # setBlock with flag 2, scheduleTick and updateNeighborsAt. Lava's longer spread delay
                # has no effect in vanilla either: LiquidBlock.onPlace has already scheduled this tick.
                fluid = new
                state = legacy_block(*new)
                self.set_block(pos, state)
                state = self.get(pos)
        self._spread(pos, state, fluid)

    # ------------------------------------------------------------- spreading

    def _drop_off(self, fluid: int) -> int:
        return 1 if fluid <= FLOWING_WATER or self.ultra_warm else 2

    def _slope_distance(self, fluid: int) -> int:
        return 4 if fluid <= FLOWING_WATER or self.ultra_warm else 2

    def _passes(self, direction: int, state: int, other: int) -> bool:
        """canPassThroughWall: no full face between the two blocks."""
        faces = self.t.faces
        a, b = faces[state], faces[other]
        return not (a == 63 or b == 63 or a >> direction & 1 or b >> OPPOSITE[direction] & 1)

    def _can_hold(self, state: int, fluid: int) -> bool:
        """canHoldFluid: waterloggable blocks only take a water source."""
        t = self.t
        if t.container[state]:
            return fluid == WATER and (state in t.waterlogged or self._is_waterlogged(state))
        return bool(t.holds[state])

    @staticmethod
    def _is_waterlogged(state: int) -> bool:
        return STATE_ID_TO_BLOCK[state][1].get("waterlogged") == "true"

    def _can_replace(self, state: int, fluid: int, direction: int) -> bool:
        """FluidState.canBeReplacedWith for the fluid already at the target (state)."""
        there = self.t.type[state]
        if there == EMPTY:
            return True
        if there <= FLOWING_WATER:
            return direction == DOWN and fluid >= LAVA
        return fluid in (WATER, FLOWING_WATER)

    def _can_spread_to(self, pos, state, direction: int, to, to_state: int, fluid: int) -> bool:
        there = self.t.type[to_state]
        if not self._can_replace(to_state, fluid, direction):
            return False
        if there >= LAVA and self.t.amount[to_state] < 4 and not _same(self.t.type[self.get(self._rel(to, UP))], there):
            return False                                # LavaFluid: height >= 0.44444445
        return self._passes(direction, state, to_state) and self._can_hold(to_state, fluid)

    def _is_source(self, state: int, fluid: int) -> bool:
        """isSourceBlockOfThisType"""
        return self.t.type[state] in (WATER, LAVA) and _same(self.t.type[state], fluid)

    def _new_liquid(self, pos, state: int, fluid: int):
        """getNewLiquid: the fluid state the neighbours give this position."""
        t = self.t
        highest = sources = 0
        for direction in HORIZONTAL:
            near = self.get(self._rel(pos, direction))
            if _same(t.type[near], fluid) and self._passes(direction, state, near):
                if t.type[near] in (WATER, LAVA):
                    sources += 1
                highest = max(highest, t.amount[near])
        water = fluid <= FLOWING_WATER
        if sources >= 2 and (self._rule("waterSourceConversion", True) if water
                             else self._rule("lavaSourceConversion", False)):
            below = self.get(self._rel(pos, DOWN))
            if t.solid[below] or self._is_source(below, fluid):
                return (WATER if water else LAVA, 8, False)
        flowing = FLOWING_WATER if water else FLOWING_LAVA
        above = self.get(self._rel(pos, UP))
        if _same(t.type[above], fluid) and self._passes(UP, state, above):
            return (flowing, 8, True)
        amount = highest - self._drop_off(fluid)
        return NO_FLUID if amount <= 0 else (flowing, amount, False)

    def _is_hole(self, state: int, below: int, fluid: int) -> bool:
        """isWaterHole: the fluid can go down here."""
        if not self._passes(DOWN, state, below):
            return False
        flowing = FLOWING_WATER if fluid <= FLOWING_WATER else FLOWING_LAVA
        return _same(self.t.type[below], fluid) or self._can_hold(below, flowing)

    def _spread(self, pos, state: int, fluid):
        below_pos = self._rel(pos, DOWN)
        below = self.get(below_pos)
        new = self._new_liquid(below_pos, below, fluid[0])
        if self._can_spread_to(pos, state, DOWN, below_pos, below, new[0]):
            self._spread_to(below_pos, below, DOWN, new)
            around = sum(self._is_source(self.get(self._rel(pos, d)), fluid[0]) for d in HORIZONTAL)
            if around >= 3:
                self._spread_to_sides(pos, state, fluid)
        elif fluid[0] in (WATER, LAVA) or not self._is_hole(state, below, fluid[0]):
            self._spread_to_sides(pos, state, fluid)

    def _spread_to_sides(self, pos, state: int, fluid):
        amount = 7 if fluid[2] else fluid[1] - self._drop_off(fluid[0])
        if amount <= 0:
            return
        targets = self._spread_targets(pos, state, fluid[0])
        for direction in (NORTH, SOUTH, WEST, EAST):            # EnumMap order
            new = targets.get(direction)
            if new is None:
                continue
            to = self._rel(pos, direction)
            to_state = self.get(to)
            if self._can_spread_to(pos, state, direction, to, to_state, new[0]):
                self._spread_to(to, to_state, direction, new)

    def _spread_targets(self, pos, state: int, fluid: int) -> dict:
        """getSpread: the sides nearest to a way down, or all of them."""
        best = 1000
        result: dict = {}
        states: dict = {}
        holes: dict = {}
        for direction in HORIZONTAL:
            to = self._rel(pos, direction)
            to_state = states[to] = self.get(to)
            new = self._new_liquid(to, to_state, fluid)
            if not self._can_pass(state, direction, to_state, new[0], fluid):
                continue
            if self._hole_at(to, to_state, fluid, holes):
                distance = 0
            else:
                # farther than the best side so far does not count
                limit = min(best, self._slope_distance(fluid))
                distance = self._slope(to, to_state, OPPOSITE[direction], limit, fluid, states, holes)
            if distance < best:
                result.clear()
            if distance <= best:
                result[direction] = new
                best = distance
        return result

    def _can_pass(self, state: int, direction: int, to_state: int, new: int, fluid: int) -> bool:
        """canPassThrough"""
        return (not self._is_source(to_state, fluid) and self._passes(direction, state, to_state)
                and self._can_hold(to_state, new))

    def _hole_at(self, pos, state: int, fluid: int, holes: dict) -> bool:
        hole = holes.get(pos)
        if hole is None:
            hole = holes[pos] = self._is_hole(state, self.get(self._rel(pos, DOWN)), fluid)
        return hole

    def _slope(self, start, state: int, back: int, limit: int, fluid: int, states: dict, holes: dict) -> int:
        """getSlopeDistance(start, 1, back): steps from the fluid to the nearest hole beyond ``start``, 1000
        when there is none within ``limit``. Vanilla walks every path; the shortest one is found breadth first."""
        flowing = FLOWING_WATER if fluid <= FLOWING_WATER else FLOWING_LAVA
        frontier, seen = [(start, state)], {start}
        for distance in range(1, limit + 1):
            reached = []
            for pos, state in frontier:
                for direction in HORIZONTAL:
                    if direction == back:
                        continue
                    to = self._rel(pos, direction)
                    if to in seen:
                        continue
                    to_state = states.get(to)
                    if to_state is None:
                        to_state = states[to] = self.get(to)
                    if self._can_pass(state, direction, to_state, flowing, fluid):
                        if self._hole_at(to, to_state, fluid, holes):
                            return distance
                        seen.add(to)
                        reached.append((to, to_state))
            frontier, back = reached, None
        return 1000

    def _spread_to(self, pos, state: int, direction: int, new):
        """spreadTo"""
        t = self.t
        lava = new[0] >= LAVA
        if lava and direction == DOWN and t.type[state] in (WATER, FLOWING_WATER):
            if t.liquid[state]:
                self.set_block(pos, self._stone)
            self._fizz(pos)
            return
        if t.container[state]:
            wet = t.waterlogged.get(state)              # SimpleWaterloggedBlock.placeLiquid
            if wet is not None and new[0] == WATER:
                self.set_block(pos, wet)
                self.schedule(pos, WATER)
            return
        if state not in t.air:                          # beforeDestroyingBlock
            if lava:
                self._fizz(pos)
            elif not t.liquid[state]:
                self.effects.append(("drop", {"pos": pos, "state": state}))
        self.set_block(pos, legacy_block(*new))

    # ----------------------------------------------- fluids of new chunks

    def _check_new_chunk(self):
        """LevelChunk.postProcessGeneration ticks the generated fluids that can flow away. Chunks saved by
        a PyMC without these rules get the same check once: their water may hang in the air."""
        pending = getattr(self.server.world_storage, "unsettled_fluids", None)
        if not pending:
            return
        while pending:
            key = pending.pop()
            chunk = self.server.world_storage.peek_generated_chunk(*key)
            if chunk is not None:           # a chunk that left the cache is queued again when it is loaded
                self.server.world_storage.fluids_checked(key)
                for pos, fluid in self._unstable_fluids(*key, chunk):
                    self.schedule(pos, fluid, 1)
                return                      # one chunk per tick

    def _unstable_fluids(self, cx: int, cz: int, chunk):
        """Flowing fluids, and sources next to or above a block they can flow into. At the chunk border
        only the neighbours in memory are looked at; the other ones do it when their turn comes."""
        t = self.t
        liquids, open_states, fluid_type = t.liquid_states, t.open_states, t.type
        peek = self.server.world_storage.peek_generated_chunk
        beside = {d: peek(cx + OFFSET[d][0], cz + OFFSET[d][2]) for d in HORIZONTAL}
        x0, z0 = cx * 16, cz * 16
        found = []

        def add(x, y, z, state):
            found.append(((x0 + x, y - 64, z0 + z), fluid_type[state]))

        for y, layer in enumerate(chunk):
            if liquids.isdisjoint(chain.from_iterable(layer)):
                if not any(other and not liquids.isdisjoint(chain.from_iterable(other[y]))
                           for other in beside.values()):
                    continue
            below_layer = chunk[y - 1] if y else None
            for z, row in enumerate(layer):
                if liquids.isdisjoint(row):
                    continue
                near = [r for r in (below_layer and below_layer[z], layer[z - 1] if z else None,
                                    layer[z + 1] if z < 15 else None, row) if r is not None]
                exposed = not all(open_states.isdisjoint(r) for r in near)
                for x, state in enumerate(row):
                    if state in liquids and (
                            fluid_type[state] in (FLOWING_WATER, FLOWING_LAVA)
                            or (exposed and any(r[x] in open_states for r in near[:-1]))
                            or (exposed and ((x and row[x - 1] in open_states)
                                             or (x < 15 and row[x + 1] in open_states)))):
                        add(x, y, z, state)
            for direction, other in beside.items():
                if other is None:
                    continue
                theirs = other[y]
                for i in range(16):
                    if direction in (NORTH, SOUTH):
                        z, oz = (0, 15) if direction == NORTH else (15, 0)
                        mine, its = layer[z][i], theirs[oz][i]
                        x, ox = i, i
                    else:
                        x, ox = (0, 15) if direction == WEST else (15, 0)
                        mine, its = layer[i][x], theirs[i][ox]
                        z, oz = i, i
                    if mine in liquids and its in open_states:
                        add(x, y, z, mine)
                    elif its in liquids and mine in open_states:
                        add(ox + OFFSET[direction][0] * 16, y, oz + OFFSET[direction][2] * 16, its)
        return found

    # ----------------------------------------------------------- persistence

    def _path(self):
        world_dir = getattr(getattr(self.server, "world_storage", None), "world_dir", None)
        return None if world_dir is None else os.path.join(str(world_dir), self.TICKS_FILE)

    def save(self):
        """Store the pending ticks (vanilla keeps them in the chunks)."""
        path = self._path()
        if path is None:
            return
        rows = [[*pos, TYPE_NAMES[fluid], max(1, due - self.tick_count)] for due, _, pos, fluid in sorted(self._heap)]
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"ticks": rows}, f)
            os.replace(path + ".tmp", path)
        except OSError as e:
            logger.warning(f"Could not save scheduled fluid ticks: {e}")

    def _load(self):
        path = self._path()
        if path is None or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                rows = json.load(f).get("ticks", [])
        except (OSError, ValueError):
            return
        for x, y, z, name, delay in rows:
            if name in TYPE_NAMES:
                self.schedule((int(x), int(y), int(z)), TYPE_NAMES.index(name), max(1, int(delay)))


def notify(server, positions):
    """Blocks changed outside the fluid code."""
    fluids = getattr(server, "fluid_system", None)
    if fluids is not None and positions:
        fluids.blocks_changed(positions)
