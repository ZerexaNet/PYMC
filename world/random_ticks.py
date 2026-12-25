"""Random ticks (block audit batch 2a).

Follows 1.21.1 ServerChunkCache.tickChunks / ServerLevel.tickChunk:

* A chunk is ticked when a non-spectator player is within 128 blocks of its
  centre (ChunkMap.playerIsCloseEnoughForSpawning: horizontal distance squared
  < 16384) and the chunk is loaded. Vanilla also needs it to be within the
  simulation distance; PyMC uses "loaded by that player" for that.
* Each 16x16x16 section of such a chunk gets ``randomTickSpeed`` (gamerule,
  default 3) positions from Level.getBlockRandomPos, a 32-bit LCG
  (``v = v * 3 + 1013904223``) shared by the whole level, and the block there
  gets its randomTick if it is randomly ticking.

The randomTick of each block follows its 1.21.1 class (CropBlock, BeetrootBlock,
TorchflowerCropBlock, FarmBlock, StemBlock, CocoaBlock, NetherWartBlock,
SweetBerryBushBlock, RedStoneOreBlock, CactusBlock, SugarCaneBlock,
BambooStalkBlock, BambooSaplingBlock, GrowingPlantHeadBlock for kelp and the
weeping / twisting / cave vines, VineBlock). Growth is written with setBlock flag 2,
like vanilla: the client and neighbour shape updates (observers) see it, but no
neighbour block updates are sent. Cactus and sugar cane age with flag 4 (shape
updates only). Fruits, new stalks, farmland turning to dirt and redstone ore use
flag 3; kelp and the vines grow with flag 3, vines spread with flag 2. Whether
sugar cane, cactus, bamboo, kelp and the vines survive, and the head / body
swap of kelp and the vines, is the redstone engines' job (world/rs/blocks.py
SurvivalTicked, GrowingPlant, Vine: updateShape, then a scheduled tick).

Not covered here: fluid random ticks (lava starting fires), ice and snow,
weather (lightning is elsewhere), bone meal on kelp and the vines, picking
glow berries, and chorus flowers (batch 3, with the End).
"""

from __future__ import annotations

import json
import math
import random
from functools import lru_cache

SECTION_COUNT = 24          # y -64 .. 319
MIN_Y = -64
PLAYER_RANGE_SQ = 16384.0   # ChunkMap.playerIsCloseEnoughForSpawning
UPDATE_ALL = 3
UPDATE_CLIENTS = 2
UPDATE_INVISIBLE = 4

_rng = random.Random()


# ---------------------------------------------------------------- data helpers

def _name_props(state):
    from .chunk_io import STATE_ID_TO_BLOCK
    return STATE_ID_TO_BLOCK.get(state or 0, ("minecraft:air", {}))


def _with(state, **props) -> int:
    from .rs.core import with_props
    return with_props(state, **props)


def _default(name: str) -> int:
    from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    return BLOCK_NAME_TO_DEFAULT_STATE[name]


@lru_cache(maxsize=None)
def block_tag(tag: str) -> frozenset[str]:
    """A block tag from tags_767.json as block names."""
    from protocol.gamedata import load_data
    from .chunk_io import _find_blocks_json
    with open(_find_blocks_json(), "r", encoding="utf-8") as f:
        by_id = {block["id"]: "minecraft:" + block["name"] for block in json.load(f)}
    return frozenset(by_id[i] for i in load_data("tags_767.json")["minecraft:block"][tag])


@lru_cache(maxsize=1)
def _motion_passable() -> frozenset[int]:
    from .block_shapes import no_collision_states
    return no_collision_states()


# ---------------------------------------------------------------- the level view

class _Level:
    """The world as a random tick sees it: block reads, setBlock with flags, light."""

    def __init__(self, server, stamp: int):
        self.server = server
        self.stamp = stamp
        self.changes: list[tuple[int, int, int, int]] = []
        self.spawned: list = []

    def get(self, x, y, z) -> int:
        if y < MIN_Y or y > 319:
            return 0
        from .editing import get_world_block
        return get_world_block(self.server, x, y, z) or 0

    def name(self, x, y, z) -> str:
        return _name_props(self.get(x, y, z))[0]

    def set(self, x, y, z, state, flags) -> None:
        from .editing import set_world_block
        if set_world_block(self.server, x, y, z, state, flags=flags, by_player=False) and flags & 2:
            self.changes.append((x, y, z, state))

    def changed(self, x, y, z, state) -> None:
        """Level.gameEvent(BLOCK_CHANGE), for the few blocks that send it when they change by themselves"""
        from .vibrations import post_at_block
        post_at_block(self.server, "block_change", (x, y, z), None, state)

    def raw_brightness(self, x, y, z) -> int:
        """Level.getRawBrightness(pos, 0): max(sky, block) light."""
        from .spawning import _light_at
        light = _light_at(self.server, x, y, z, self.stamp)
        return 0 if light is None else max(light)

    def is_raining_at(self, x, y, z) -> bool:
        """Level.isRainingAt, without the biome check: rain and nothing that blocks
        motion (or holds fluid) above."""
        if getattr(self.server, "weather", "clear") not in ("rain", "thunder"):
            return False
        passable = _motion_passable()
        for yy in range(y, 320):
            state = self.get(x, yy, z)
            if state and (state not in passable or _has_fluid(state)):
                return False
        return True


def _has_fluid(state) -> bool:
    name, props = _name_props(state)
    return name in _WATER_BLOCKS or name == "minecraft:lava" or props.get("waterlogged") == "true"


_WATER_BLOCKS = frozenset({"minecraft:water", "minecraft:bubble_column", "minecraft:kelp",
                           "minecraft:kelp_plant", "minecraft:seagrass", "minecraft:tall_seagrass"})


def _is_water(state) -> bool:
    """FluidTags.WATER at a block: water, blocks that are always water, waterlogged."""
    name, props = _name_props(state)
    return name in _WATER_BLOCKS or props.get("waterlogged") == "true"


# ---------------------------------------------------------------- crops

_CROPS = {   # block -> (max age, beetroot-style 1/3 skip, state at max age or None)
    "minecraft:wheat": (7, False), "minecraft:carrots": (7, False), "minecraft:potatoes": (7, False),
    "minecraft:beetroots": (3, True), "minecraft:torchflower_crop": (2, True),
}


def growth_speed(level: _Level, name: str, x, y, z) -> float:
    """CropBlock.getGrowthSpeed: farmland below (moist counts triple, the centre
    fully, the 8 around a quarter), halved when the same crop grows on both axes
    or on a diagonal."""
    speed = 1.0
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            below, props = _name_props(level.get(x + dx, y - 1, z + dz))
            value = 0.0
            if below == "minecraft:farmland":
                value = 3.0 if int(props.get("moisture", "0")) > 0 else 1.0
            if dx or dz:
                value /= 4.0
            speed += value
    west, east = level.name(x - 1, y, z) == name, level.name(x + 1, y, z) == name
    north, south = level.name(x, y, z - 1) == name, level.name(x, y, z + 1) == name
    if (west or east) and (north or south):
        speed /= 2.0
    elif (level.name(x - 1, y, z - 1) == name or level.name(x + 1, y, z - 1) == name
          or level.name(x + 1, y, z + 1) == name or level.name(x - 1, y, z + 1) == name):
        speed /= 2.0
    return speed


def _crop_tick(level: _Level, state, x, y, z, rng) -> None:
    name, props = _name_props(state)
    max_age, skip_third = _CROPS[name]
    if skip_third and rng.randrange(3) == 0:
        return
    if level.raw_brightness(x, y, z) < 9:
        return
    age = int(props.get("age", "0"))
    if age >= max_age:
        return
    speed = growth_speed(level, name, x, y, z)
    if rng.randrange(int(25.0 / speed) + 1) == 0:
        if name == "minecraft:torchflower_crop" and age + 1 == max_age:
            level.set(x, y, z, _default("minecraft:torchflower"), UPDATE_CLIENTS)
        else:
            level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_CLIENTS)


_STEMS = {"minecraft:melon_stem": ("minecraft:melon", "minecraft:attached_melon_stem"),
          "minecraft:pumpkin_stem": ("minecraft:pumpkin", "minecraft:attached_pumpkin_stem")}
_HORIZONTAL = (("north", 0, -1), ("east", 1, 0), ("south", 0, 1), ("west", -1, 0))  # Direction.Plane.HORIZONTAL


def _stem_tick(level: _Level, state, x, y, z, rng) -> None:
    name, props = _name_props(state)
    if level.raw_brightness(x, y, z) < 9:
        return
    if rng.randrange(int(25.0 / growth_speed(level, name, x, y, z)) + 1) != 0:
        return
    age = int(props.get("age", "0"))
    if age < 7:
        level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_CLIENTS)
        return
    facing, dx, dz = _HORIZONTAL[rng.randrange(4)]
    tx, tz = x + dx, z + dz
    below = level.name(tx, y - 1, tz)
    if level.get(tx, y, tz) == 0 and (below == "minecraft:farmland" or below in block_tag("minecraft:dirt")):
        fruit, attached = _STEMS[name]
        level.set(tx, y, tz, _default(fruit), UPDATE_ALL)
        level.set(x, y, z, _with(_default(attached), facing=facing), UPDATE_ALL)


def _cocoa_tick(level: _Level, state, x, y, z, rng) -> None:
    if rng.randrange(5) == 0:
        age = int(_name_props(state)[1].get("age", "0"))
        if age < 2:
            level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_CLIENTS)


def _nether_wart_tick(level: _Level, state, x, y, z, rng) -> None:
    age = int(_name_props(state)[1].get("age", "0"))
    if age < 3 and rng.randrange(10) == 0:
        level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_CLIENTS)


def _sweet_berry_tick(level: _Level, state, x, y, z, rng) -> None:
    age = int(_name_props(state)[1].get("age", "0"))
    if age < 3 and rng.randrange(5) == 0 and level.raw_brightness(x, y + 1, z) >= 9:
        level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_CLIENTS)
        level.changed(x, y, z, _with(state, age=str(age + 1)))


# ---------------------------------------------------------------- tall plants (2a-2)

BAMBOO = "minecraft:bamboo"


def _is_empty(level: _Level, x, y, z) -> bool:
    from .rs.blocks import is_empty_block
    return is_empty_block(level.get(x, y, z))


def _column_tick(level: _Level, state, x, y, z, rng) -> None:
    """CactusBlock / SugarCaneBlock.randomTick: a column shorter than 3 ages; at age 15
    it grows a block on top (flag 3) and the age goes back to 0. The age is written with
    flag 4: no client update and no block updates, only shape updates (observers)."""
    if not _is_empty(level, x, y + 1, z):
        return
    name, props = _name_props(state)
    height = 1
    while level.name(x, y - height, z) == name:
        height += 1
    if height >= 3:
        return
    age = int(props.get("age", "0"))
    if age == 15:
        level.set(x, y + 1, z, _default(name), UPDATE_ALL)
        level.set(x, y, z, _with(state, age="0"), UPDATE_INVISIBLE)
        # CactusBlock then calls level.neighborChanged on the new block; cactus has no
        # neighborChanged, so that does nothing
    else:
        level.set(x, y, z, _with(state, age=str(age + 1)), UPDATE_INVISIBLE)


def _bamboo_height_below(level: _Level, x, y, z) -> int:
    """BambooStalkBlock.getHeightBelowUpToMax."""
    height = 0
    while height < 16 and level.name(x, y - height - 1, z) == BAMBOO:
        height += 1
    return height


def grow_bamboo(level: _Level, state, x, y, z, rng, height: int) -> None:
    """BambooStalkBlock.growBamboo: a stalk on top; leaves move up the top three stalks."""
    below, below2 = level.get(x, y - 1, z), level.get(x, y - 2, z)
    below_name, below_props = _name_props(below)
    leaves = "none"
    if height >= 1:
        if below_name != BAMBOO or below_props.get("leaves") == "none":
            leaves = "small"
        else:
            leaves = "large"
            if _name_props(below2)[0] == BAMBOO:
                level.set(x, y - 1, z, _with(below, leaves="small"), UPDATE_ALL)
                level.set(x, y - 2, z, _with(below2, leaves="none"), UPDATE_ALL)
    age = "1" if _name_props(state)[1].get("age") == "1" or _name_props(below2)[0] == BAMBOO else "0"
    stage = "1" if (height >= 11 and rng.random() < 0.25) or height == 15 else "0"
    level.set(x, y + 1, z, _with(_default(BAMBOO), age=age, leaves=leaves, stage=stage), UPDATE_ALL)


def _bamboo_tick(level: _Level, state, x, y, z, rng) -> None:
    """BambooStalkBlock.randomTick (stage 0 only): 1 in 3, air above with light >= 9, under 16 tall."""
    if rng.randrange(3) == 0 and _is_empty(level, x, y + 1, z) and level.raw_brightness(x, y + 1, z) >= 9:
        height = _bamboo_height_below(level, x, y, z) + 1
        if height < 16:
            grow_bamboo(level, state, x, y, z, rng, height)


def _bamboo_sapling_tick(level: _Level, state, x, y, z, rng) -> None:
    """BambooSaplingBlock.randomTick: a small-leaved stalk on top (the sapling's updateShape
    then turns it into bamboo)."""
    if rng.randrange(3) == 0 and _is_empty(level, x, y + 1, z) and level.raw_brightness(x, y + 1, z) >= 9:
        level.set(x, y + 1, z, _with(_default(BAMBOO), leaves="small"), UPDATE_ALL)


# ---------------------------------------------------------------- kelp and the vines (2a-3)

_GROWING_HEADS = {   # GrowingPlantHeadBlock: head -> (dy, growPerTickProbability)
    "minecraft:kelp": (1, 0.14),
    "minecraft:weeping_vines": (-1, 0.1),
    "minecraft:twisting_vines": (1, 0.1),
    "minecraft:cave_vines": (-1, 0.1),
}
GROWING_MAX_AGE = 25


def _growing_head_tick(level: _Level, state, x, y, z, rng) -> None:
    """GrowingPlantHeadBlock.randomTick: below age 25, with its chance, the head grows one
    block on (setBlockAndUpdate, flag 3) into water (kelp: Blocks.WATER at any level) or air
    (the vines: NetherVines.isValidGrowthState / CaveVinesBlock), age + 1. Cave vines get
    berries 11 % of the time. The old head's updateShape then turns it into the body."""
    name, props = _name_props(state)
    dy, chance = _GROWING_HEADS[name]
    age = int(props.get("age", "0"))
    if age >= GROWING_MAX_AGE or not rng.random() < chance:
        return
    target = level.get(x, y + dy, z)
    if name == "minecraft:kelp":
        if _name_props(target)[0] != "minecraft:water":
            return
    elif not _is_empty(level, x, y + dy, z):
        return
    grown = _with(state, age=str(age + 1))
    if name == "minecraft:cave_vines":
        grown = _with(grown, berries="true" if rng.random() < 0.11 else "false")
    level.set(x, y + dy, z, grown, UPDATE_ALL)


VINE = "minecraft:vine"
_DIRECTIONS = ("down", "up", "north", "south", "west", "east")      # Direction.values()
_STEP = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1),
         "west": (-1, 0, 0), "east": (1, 0, 0)}
_CLOCKWISE = {"north": "east", "east": "south", "south": "west", "west": "north"}
_COUNTER = {v: k for k, v in _CLOCKWISE.items()}
_OPPOSITE = {"down": "up", "up": "down", "north": "south", "south": "north", "west": "east", "east": "west"}
_PLANE = ("north", "east", "south", "west")                           # Direction.Plane.HORIZONTAL


def _step(x, y, z, direction):
    dx, dy, dz = _STEP[direction]
    return x + dx, y + dy, z + dz


def _vine_acceptable(level: _Level, x, y, z, direction) -> bool:
    """VineBlock.isAcceptableNeighbour: the block's face towards the vine is full."""
    from .rs.blocks import is_face_sturdy
    return is_face_sturdy(level.get(x, y, z), _OPPOSITE[direction])


def _vine_supported(level: _Level, state, x, y, z, direction) -> bool:
    """VineBlock.canSupportAtFace."""
    if direction == "down":
        return False
    if _vine_acceptable(level, *_step(x, y, z, direction), direction):
        return True
    if direction == "up":
        return False
    above = level.get(x, y + 1, z)
    return _name_props(above)[0] == VINE and _name_props(above)[1].get(direction) == "true"


def _vine_can_spread(level: _Level, x, y, z) -> bool:
    """VineBlock.canSpread: fewer than 5 vines in the 9x3x9 box around it (itself included)."""
    left = 5
    for xx in range(x - 4, x + 5):
        for yy in range(y - 1, y + 2):
            for zz in range(z - 4, z + 5):
                if level.name(xx, yy, zz) == VINE:
                    left -= 1
                    if left <= 0:
                        return False
    return True


def _vine_horizontal(state) -> bool:
    props = _name_props(state)[1]
    return any(props.get(d) == "true" for d in _PLANE)


def _vine_tick(level: _Level, state, x, y, z, rng) -> None:
    """VineBlock.randomTick (gamerule doVinesSpread): 1 in 4, a random direction.
    Sideways onto a face it does not have: round a corner into the air there, onto a
    block beside it, or (5 %) under a full face above; or take that face. Up: take the top
    face, or grow into the air above with some of its faces. Otherwise (and down): pass
    random faces to the air or vine below. Every change is flag 2."""
    gamerules = getattr(level.server, "gamerules", None)
    if gamerules is not None and not gamerules.get("doVinesSpread", True):
        return
    if rng.randrange(4) != 0:
        return
    direction = _DIRECTIONS[rng.randrange(6)]
    props = _name_props(state)[1]
    default = _default(VINE)
    if direction in _CLOCKWISE and props.get(direction) != "true":
        if not _vine_can_spread(level, x, y, z):
            return
        tx, ty, tz = _step(x, y, z, direction)
        if _is_empty(level, tx, ty, tz):
            cw, ccw = _CLOCKWISE[direction], _COUNTER[direction]
            has_cw, has_ccw = props.get(cw) == "true", props.get(ccw) == "true"
            cw_pos, ccw_pos = _step(tx, ty, tz, cw), _step(tx, ty, tz, ccw)
            if has_cw and _vine_acceptable(level, *cw_pos, cw):
                level.set(tx, ty, tz, _with(default, **{cw: "true"}), UPDATE_CLIENTS)
            elif has_ccw and _vine_acceptable(level, *ccw_pos, ccw):
                level.set(tx, ty, tz, _with(default, **{ccw: "true"}), UPDATE_CLIENTS)
            else:
                back = _OPPOSITE[direction]
                if has_cw and _is_empty(level, *cw_pos) and _vine_acceptable(level, *_step(x, y, z, cw), back):
                    level.set(*cw_pos, _with(default, **{back: "true"}), UPDATE_CLIENTS)
                elif has_ccw and _is_empty(level, *ccw_pos) and _vine_acceptable(level, *_step(x, y, z, ccw), back):
                    level.set(*ccw_pos, _with(default, **{back: "true"}), UPDATE_CLIENTS)
                elif rng.random() < 0.05 and _vine_acceptable(level, tx, ty + 1, tz, "up"):
                    level.set(tx, ty, tz, _with(default, up="true"), UPDATE_CLIENTS)
        elif _vine_acceptable(level, tx, ty, tz, direction):
            level.set(x, y, z, _with(state, **{direction: "true"}), UPDATE_CLIENTS)
        return
    if direction == "up" and y < 319:
        if _vine_supported(level, state, x, y, z, "up"):
            level.set(x, y, z, _with(state, up="true"), UPDATE_CLIENTS)
            return
        if _is_empty(level, x, y + 1, z):
            if not _vine_can_spread(level, x, y, z):
                return
            grown = state
            for side in _PLANE:
                if rng.randrange(2) == 0 or not _vine_acceptable(level, *_step(x, y + 1, z, side), side):
                    grown = _with(grown, **{side: "false"})
            if _vine_horizontal(grown):
                level.set(x, y + 1, z, grown, UPDATE_CLIENTS)
            return
    if y > MIN_Y:
        below = level.get(x, y - 1, z)
        below_is_air = _is_empty(level, x, y - 1, z)
        if below_is_air or _name_props(below)[0] == VINE:
            base = default if below_is_air else below
            grown = base
            for side in _PLANE:     # VineBlock.copyRandomFaces
                if rng.randrange(2) == 0 and props.get(side) == "true":
                    grown = _with(grown, **{side: "true"})
            if grown != base and _vine_horizontal(grown):
                level.set(x, y - 1, z, grown, UPDATE_CLIENTS)


# ---------------------------------------------------------------- farmland

def _near_water(level: _Level, x, y, z) -> bool:
    """FarmBlock.isNearWater: water within 4 blocks horizontally, at y or y + 1."""
    for dy in (0, 1):
        for dx in range(-4, 5):
            for dz in range(-4, 5):
                if _is_water(level.get(x + dx, y + dy, z + dz)):
                    return True
    return False


_FARMLAND_ONLY = frozenset({"minecraft:wheat", "minecraft:carrots", "minecraft:potatoes",
                            "minecraft:beetroots", "minecraft:torchflower_crop", "minecraft:pitcher_crop",
                            "minecraft:melon_stem", "minecraft:pumpkin_stem",
                            "minecraft:attached_melon_stem", "minecraft:attached_pumpkin_stem"})


def turn_to_dirt(level: _Level, x, y, z) -> None:
    """FarmBlock.turnToDirt (setBlockAndUpdate). A crop on top can no longer stay
    (CropBlock.mayPlaceOn needs farmland) and breaks with its drops."""
    level.set(x, y, z, _default("minecraft:dirt"), UPDATE_ALL)
    level.changed(x, y, z, _default("minecraft:dirt"))
    above = level.get(x, y + 1, z)
    if _name_props(above)[0] in _FARMLAND_ONLY:
        _destroy(level, x, y + 1, z, above)


def _destroy(level: _Level, x, y, z, state) -> None:
    """Level.destroyBlock(pos, true): drops from the loot table, then air."""
    from .block_behavior import get_block_drops
    name, props = _name_props(state)
    level.set(x, y, z, 0, UPDATE_ALL)
    manager = getattr(level.server, "entity_manager", None)
    if manager is None:
        return
    for stack in get_block_drops(name, None, props, check_tool=False):
        # Block.popResource: a random point in the middle half of the block
        ex, ey, ez = (c + 0.25 + _rng.random() * 0.5 for c in (x, y, z))
        level.spawned.append(manager.create_item(ex, ey - 0.125, ez, item_name=stack.item_id,
                                                 count=stack.count, stack=stack))


def _farmland_tick(level: _Level, state, x, y, z, rng) -> None:
    moisture = int(_name_props(state)[1].get("moisture", "0"))
    if not _near_water(level, x, y, z) and not level.is_raining_at(x, y + 1, z):
        if moisture > 0:
            level.set(x, y, z, _with(state, moisture=str(moisture - 1)), UPDATE_CLIENTS)
        elif level.name(x, y + 1, z) not in block_tag("minecraft:maintains_farmland"):
            turn_to_dirt(level, x, y, z)
    elif moisture < 7:
        level.set(x, y, z, _with(state, moisture="7"), UPDATE_CLIENTS)


# ---------------------------------------------------------------- redstone ore

REDSTONE_ORES = frozenset({"minecraft:redstone_ore", "minecraft:deepslate_redstone_ore"})


def _redstone_ore_tick(level: _Level, state, x, y, z, rng) -> None:
    if _name_props(state)[1].get("lit") == "true":
        level.set(x, y, z, _with(state, lit="false"), UPDATE_ALL)


async def light_redstone_ore(server, x, y, z) -> bool:
    """RedStoneOreBlock.interact: lit = true (flag 3). True if it was unlit ore."""
    from .editing import get_world_block, set_world_block
    state = get_world_block(server, x, y, z)
    name, props = _name_props(state)
    if name not in REDSTONE_ORES or props.get("lit") == "true":
        return False
    lit = _with(state, lit="true")
    set_world_block(server, x, y, z, lit, by_player=False)
    from handlers.play.blocks import _broadcast_block_change
    await _broadcast_block_change(server, x, y, z, lit)
    return True


async def on_step(conn, server) -> None:
    """RedStoneOreBlock.stepOn: an entity on the ore that is not sneaking
    (isSteppingCarefully) lights it. The block is Entity.getOnPos: 0.2 below the feet."""
    if not getattr(conn, "on_ground", False) or getattr(conn, "sneaking", False) \
            or getattr(conn, "gamemode", "") == "spectator":
        return
    x, y, z = math.floor(conn.x), math.floor(conn.y - 0.2), math.floor(conn.z)
    await light_redstone_ore(server, x, y, z)


# ---------------------------------------------------------------- dispatch

_TICKERS = {
    "minecraft:farmland": _farmland_tick,
    "minecraft:melon_stem": _stem_tick, "minecraft:pumpkin_stem": _stem_tick,
    "minecraft:cocoa": _cocoa_tick, "minecraft:nether_wart": _nether_wart_tick,
    "minecraft:sweet_berry_bush": _sweet_berry_tick,
    "minecraft:redstone_ore": _redstone_ore_tick, "minecraft:deepslate_redstone_ore": _redstone_ore_tick,
    "minecraft:cactus": _column_tick, "minecraft:sugar_cane": _column_tick,
    BAMBOO: _bamboo_tick, "minecraft:bamboo_sapling": _bamboo_sapling_tick,
    VINE: _vine_tick, **{name: _growing_head_tick for name in _GROWING_HEADS},
    **{name: _crop_tick for name in _CROPS},
}


@lru_cache(maxsize=1)
def ticking_states() -> dict[int, object]:
    """State id -> randomTick, for the states that are randomly ticking
    (BlockBehaviour.isRandomlyTicking: crops below max age, lit redstone ore, ...)."""
    from .chunk_io import STATE_ID_TO_BLOCK
    out = {}
    for state, (name, props) in STATE_ID_TO_BLOCK.items():
        tick = _TICKERS.get(name)
        if tick is None:
            continue
        if name in _CROPS and int(props.get("age", "0")) >= _CROPS[name][0]:
            continue
        if name in ("minecraft:cocoa",) and props.get("age") == "2":
            continue
        if name in ("minecraft:nether_wart", "minecraft:sweet_berry_bush") and props.get("age") == "3":
            continue
        if name in REDSTONE_ORES and props.get("lit") != "true":
            continue
        if name == BAMBOO and props.get("stage") != "0":
            continue
        if name in _GROWING_HEADS and int(props.get("age", "0")) >= GROWING_MAX_AGE:
            continue
        out[state] = tick
    return out


def _to_int32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def block_random_pos(server, x0: int, y0: int, z0: int) -> tuple[int, int, int]:
    """Level.getBlockRandomPos(x, y, z, 15)."""
    v = _to_int32(getattr(server, "_random_tick_lcg", 0) * 3 + 1013904223)
    server._random_tick_lcg = v
    i = v >> 2
    return x0 + (i & 15), y0 + ((i >> 16) & 15), z0 + ((i >> 8) & 15)


def ticking_chunks(server) -> list[tuple[int, int]]:
    """Loaded chunks with a non-spectator player within 128 blocks of their centre."""
    out = set()
    for player in server.get_online_players():
        if getattr(player, "gamemode", "") == "spectator":
            continue
        px, pz = player.x, player.z
        for cx, cz in getattr(player, "loaded_chunks", ()):
            dx, dz = cx * 16 + 8 - px, cz * 16 + 8 - pz
            if dx * dx + dz * dz < PLAYER_RANGE_SQ:
                out.add((cx, cz))
    return sorted(out)


SECTION_REFRESH = 1200      # ticks before a chunk's ticking sections are scanned again
SCANS_PER_TICK = 16         # new chunks scanned per tick (the rest wait a tick or two)


def _sections_cache(server) -> dict:
    return server.__dict__.setdefault("_random_tick_sections", {})


def invalidate(server, cx: int, cz: int) -> None:
    """A chunk changed: scan its sections again before the next random tick."""
    cache = server.__dict__.get("_random_tick_sections")
    if cache:
        cache.pop((cx, cz), None)
    from .block_index import invalidate_all
    invalidate_all(server, cx, cz)


def ticking_sections(chunk, table) -> tuple[int, ...]:
    """LevelChunkSection.isRandomlyTicking: the sections holding a randomly ticking state."""
    from itertools import chain
    keys = table.keys()
    return tuple(section for section in range(SECTION_COUNT)
                 if not keys.isdisjoint(chain.from_iterable(chain.from_iterable(
                     chunk[section * 16:section * 16 + 16]))))


async def tick(server, tick_count: int) -> None:
    gamerules = getattr(server, "gamerules", None)
    speed = int(gamerules.get("randomTickSpeed", 3)) if gamerules is not None else 3
    if speed <= 0:
        return
    if getattr(server, "_random_tick_lcg", None) is None:
        server._random_tick_lcg = _to_int32(_rng.getrandbits(32))
    table = ticking_states()
    level = _Level(server, tick_count)
    storage = server.world_storage
    cache = _sections_cache(server)
    scans = 0
    v = server._random_tick_lcg & 0xFFFFFFFF
    for cx, cz in ticking_chunks(server):
        chunk = storage.load_generated_chunk(cx, cz)
        if chunk is None:
            continue
        entry = cache.get((cx, cz))
        if entry is None or tick_count - entry[0] >= SECTION_REFRESH or tick_count < entry[0]:
            if scans >= SCANS_PER_TICK and entry is None:
                continue
            if scans < SCANS_PER_TICK:
                scans += 1
                entry = cache[(cx, cz)] = (tick_count, ticking_sections(chunk, table))
        sections = entry[1]
        if not sections:
            continue
        x0, z0 = cx * 16, cz * 16
        hits = []
        # Level.getBlockRandomPos for each ticking section, bottom to top, speed times each
        for section in sections:
            base = section * 16
            for _ in range(speed):
                v = (v * 3 + 1013904223) & 0xFFFFFFFF
                i = (v - 0x100000000 if v & 0x80000000 else v) >> 2
                ly, lz, lx = base + ((i >> 16) & 15), (i >> 8) & 15, i & 15
                if chunk[ly][lz][lx] in table:
                    hits.append((lx, ly, lz))
        # run the hits in order, re-reading the block (an earlier hit may have changed it)
        for lx, ly, lz in hits:
            chunk = storage.load_generated_chunk(cx, cz) or chunk
            state = chunk[ly][lz][lx]
            ticker = table.get(state)
            if ticker is not None:
                ticker(level, state, x0 + lx, ly + MIN_Y, z0 + lz, _rng)
    server._random_tick_lcg = _to_int32(v)
    await flush(server, level)


async def flush(server, level: _Level) -> None:
    """Send what the random ticks of this tick changed."""
    if level.changes:
        from handlers.play.blocks import _broadcast_block_changes
        await _broadcast_block_changes(server, level.changes)
    if level.spawned:
        from handlers.play.entities import broadcast_entity_spawn
        for entity in level.spawned:
            if entity is not None:
                await broadcast_entity_spawn(server, entity)


class RedstoneOreBehavior:
    """RedStoneOreBlock.useItemOn: light the ore; PASS (the held block item is
    placed) when holding a BlockItem, otherwise SUCCESS."""

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        await light_redstone_ore(server, x, y, z)
        from .placement import block_for_item
        inv = getattr(conn, "inventory_obj", None)
        held = inv.get_held_item_from_slot(conn.selected_hotbar_slot) if inv is not None else None
        return not (held is not None and not held.is_empty and block_for_item(held.item_id))

    def is_interactive(self) -> bool:
        return True


def register(behaviors: dict) -> None:
    from .block_behavior import BlockBehavior
    behavior = type("RedstoneOre", (RedstoneOreBehavior, BlockBehavior), {})()
    for name in REDSTONE_ORES:
        behaviors[name] = behavior
