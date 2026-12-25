"""Lightning and lightning rods.

* ServerLevel.tickChunk: where and how often lightning strikes in a thunderstorm (natural_strikes).
* ServerLevel.findLightningRod: a lightning rod within 128 blocks of where a bolt would
  land, that is the top block of its column (WORLD_SURFACE heightmap - 1), takes the bolt.
  The nearest one wins; the bolt lands on top of it (Vec3.atBottomCenterOf(rod.above())).
* LightningBolt.powerLightningRod: the block under the bolt (getStrikePosition) gets
  onLightningStrike; a lightning rod is powered for 8 ticks by the redstone engine.

Vanilla only searches rods in loaded chunks (the POI manager); PyMC searches the chunks
loaded by players, through a per-chunk index (world/block_index.py).

Not here: fire, skeleton horse traps and cleaning copper.
"""

from __future__ import annotations

import math
import random
from functools import cache

from .block_index import ChunkBlockIndex, player_chunks

ROD = "minecraft:lightning_rod"
RANGE = 128
TOP_Y = 319
STRIKE_CHANCE = 100000
DAMAGE_RADIUS = 3.0

_RODS = ChunkBlockIndex("lightning_rod", (ROD,))


def _name(state) -> str:
    from .chunk_io import STATE_ID_TO_BLOCK
    return STATE_ID_TO_BLOCK.get(state or 0, ("minecraft:air", {}))[0]


_AIR = ("minecraft:air", "minecraft:cave_air", "minecraft:void_air")


def _is_top_block(server, x, y, z) -> bool:
    """y == WORLD_SURFACE height - 1: nothing but air above."""
    from .editing import get_world_block
    return all(_name(get_world_block(server, x, yy, z)) in _AIR for yy in range(y + 1, TOP_Y + 1))


def find_lightning_rod(server, x: int, y: int, z: int, now: int = 0):
    """The nearest top-of-column lightning rod within 128 blocks of (x, y, z), or None."""
    loaded = set(player_chunks(server))
    best, best_d = None, None
    for cx in range((x - RANGE) >> 4, ((x + RANGE) >> 4) + 1):
        for cz in range((z - RANGE) >> 4, ((z + RANGE) >> 4) + 1):
            if (cx, cz) not in loaded:
                continue
            for rx, ry, rz in _RODS.positions(server, cx, cz, now) or ():
                d = (rx - x) ** 2 + (ry - y) ** 2 + (rz - z) ** 2
                if d > RANGE * RANGE or (best_d is not None and d >= best_d):
                    continue
                if _is_top_block(server, rx, ry, rz):
                    best, best_d = (rx, ry, rz), d
    return best


def motion_blocking_height(server, x: int, z: int):
    """Heightmap MOTION_BLOCKING: one above the highest block that blocks motion or holds
    fluid, or None when the chunk is not there."""
    from .editing import get_world_block
    from .random_ticks import _has_fluid, _motion_passable
    passable = _motion_passable()
    for y in range(TOP_Y, -65, -1):
        state = get_world_block(server, x, y, z)
        if state is None:
            return None
        if state and (state not in passable or _has_fluid(state)):
            return y + 1
    return -64


def _living(server) -> list:
    """Living mobs and players. Spectators too: vanilla passes its own filter, without NO_SPECTATORS."""
    return server.entity_manager.of_kind("mob") + [p for p in server.get_online_players()
                                                   if not getattr(p, "_dead", False)]


def _can_see_sky(server, x: int, y: int, z: int, now: int) -> bool:
    """Level.canSeeSky(pos): full sky light"""
    from .spawning import _light_at
    light = _light_at(server, x, y, z, now) if -64 <= y <= TOP_Y else None
    return light is not None and light[1] >= 15


def strike_target(server, x: int, z: int, now: int = 0, rng=random):
    """ServerLevel.findLightningTargetAround: the block position a bolt in this column goes to.
    A lightning rod in range, else a random living entity under the open sky within 3 blocks of
    the column (from the surface up), else the surface. None when the chunk is not there."""
    surface = motion_blocking_height(server, x, z)
    if surface is None:
        return None
    rod = find_lightning_rod(server, x, surface, z, now)
    if rod is not None:
        return rod[0], rod[1] + 1, rod[2]
    box = (x - 3, surface - 3, z - 3), (x + 4, TOP_Y + 5, z + 4)
    exposed = [pos for entity in _living(server) if _touches(entity, *box)
               and _can_see_sky(server, *(pos := (math.floor(entity.x), math.floor(entity.y), math.floor(entity.z))), now)]
    return rng.choice(exposed) if exposed else (x, surface, z)


def _touches(entity, low, high) -> bool:
    """Whether an entity's box meets the box from low to high."""
    height = float((getattr(entity, "profile", None) or {}).get("height", 1.8))
    return (entity.x + 0.3 > low[0] and entity.x - 0.3 < high[0] and entity.y + height > low[1]
            and entity.y < high[1] and entity.z + 0.3 > low[2] and entity.z - 0.3 < high[2])


def hit_by(bolt, entities) -> list:
    """LightningBolt.tick: the entities within 3 blocks of the bolt, up to 9 blocks above it"""
    r = DAMAGE_RADIUS
    low, high = (bolt.x - r, bolt.y - r, bolt.z - r), (bolt.x + r, bolt.y + 6.0 + r, bolt.z + r)
    return [entity for entity in entities if _touches(entity, low, high)]


@cache
def _biome_climates() -> dict[int, tuple[bool, float]]:
    """Biome id -> (has precipitation, temperature), from the vanilla registry"""
    from protocol.gamedata import load_data
    from .biomes import BIOME_NAME_TO_ID
    entries = load_data("registries_767.json")["minecraft:worldgen/biome"]
    return {biome: (bool(entries[name]["value"]["has_precipitation"]["value"]),
                    float(entries[name]["value"]["temperature"]["value"]))
            for name, biome in BIOME_NAME_TO_ID.items()}


def _rains_in_biome(server, x: int, y: int, z: int) -> bool:
    """Biome.getPrecipitationAt == RAIN: not dry, and too warm for snow. Leaves out the small
    noise vanilla adds above y 80 and the warm patches of frozen oceans."""
    load = getattr(server.world_storage, "load_generated_chunk_with_biomes", None)
    loaded = load(x >> 4, z >> 4) if load is not None else None
    if loaded is None or loaded[1] is None:
        return True                         # chunks without biomes count as plains
    section = min(max((y + 64) >> 4, 0), len(loaded[1]) - 1)
    biome = loaded[1][section][((y >> 2) & 3) * 16 + ((z >> 2) & 3) * 4 + ((x >> 2) & 3)]
    wet, temperature = _biome_climates().get(biome, (True, 0.8))
    if y > 80:
        temperature -= (y - 80) * 0.05 / 40.0
    return wet and temperature >= 0.15


def natural_strikes(server, now: int = 0, rng=random) -> list[tuple[int, int, int]]:
    """ServerLevel.tickChunk during a thunderstorm: each ticking chunk has a 1 in 100000 chance per
    tick to aim a bolt at a random column; it strikes if it rains where the bolt would land."""
    from .random_ticks import _Level, block_random_pos, ticking_chunks
    strikes = []
    for cx, cz in ticking_chunks(server):
        if rng.randrange(STRIKE_CHANCE):
            continue
        x, _, z = block_random_pos(server, cx * 16, 0, cz * 16)
        target = strike_target(server, x, z, now, rng)
        if target is not None and _Level(server, now).is_raining_at(*target) and _rains_in_biome(server, *target):
            strikes.append(target)
    return strikes


def power_lightning_rod(server, bolt_x: float, bolt_y: float, bolt_z: float) -> bool:
    """LightningBolt.tick: the lightning_strike game event and powerLightningRod, both at the block
    at getStrikePosition (just under the bolt).
    True if it was a lightning rod."""
    if getattr(server, "world_storage", None) is None:
        return False
    from .editing import get_world_block
    x, y, z = math.floor(bolt_x), math.floor(bolt_y - 1.0e-6), math.floor(bolt_z)
    from .vibrations import post_at_block
    post_at_block(server, "lightning_strike", (x, y, z))         # LightningBolt.tick
    if _name(get_world_block(server, x, y, z)) != ROD:
        return False
    engine = getattr(server, "redstone_engine", None)
    strike = getattr(engine, "on_lightning_strike", None)
    if strike is not None:
        strike(x, y, z)
    return True
