"""Lightning and lightning rods (batch 2c).

* ServerLevel.findLightningRod: a lightning rod within 128 blocks of where a bolt would
  land, that is the top block of its column (WORLD_SURFACE heightmap - 1), takes the bolt.
  The nearest one wins; the bolt lands on top of it (Vec3.atBottomCenterOf(rod.above())).
* LightningBolt.powerLightningRod: the block under the bolt (getStrikePosition) gets
  onLightningStrike; a lightning rod is powered for 8 ticks by the redstone engine.

Vanilla only searches rods in loaded chunks (the POI manager); PyMC searches the chunks
loaded by players, through a per-chunk index (world/block_index.py).
"""

from __future__ import annotations

import math

from .block_index import ChunkBlockIndex, player_chunks

ROD = "minecraft:lightning_rod"
RANGE = 128
TOP_Y = 319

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


def strike_target(server, x: float, y: float, z: float, now: int = 0) -> tuple[float, float, float]:
    """Where a bolt aimed at (x, y, z) lands: on top of a lightning rod in range of the
    surface there (ServerLevel.findLightningTargetAround), or as aimed."""
    if getattr(server, "world_storage", None) is None:
        return x, y, z
    bx, bz = math.floor(x), math.floor(z)
    surface = motion_blocking_height(server, bx, bz)
    rod = find_lightning_rod(server, bx, math.floor(y) if surface is None else surface, bz, now)
    if rod is None:
        return x, y, z
    return rod[0] + 0.5, rod[1] + 1.0, rod[2] + 0.5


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
