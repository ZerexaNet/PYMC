"""Daylight detectors (batch 2b), following 1.21.1 DaylightDetectorBlock.

* The block entity ticker runs on the server in dimensions with sky light, and every
  20 game ticks (``level.getGameTime() % 20 == 0``) calls updateSignalStrength:

  - ``i = sky light at the detector - level.getSkyDarken()``
  - inverted: ``15 - i``; otherwise, when ``i > 0``, the sun angle is pulled 20 % towards
    noon (0 or 2 pi) and ``i = round(i * cos(angle))``
  - clamped to 0..15 and written with flag 3 when the power changes.

Sky light comes from world/lighting.py, cached per chunk like mob spawning's
(world/spawning.py, up to CHUNK_LIGHT_TTL ticks).

* Use (DaylightDetectorBlock.useWithoutItem): a player who may build flips ``inverted``
  (flag 2) and the power is updated at once. Players who may not build (adventure mode)
  get PASS: the click goes on to the held item.

The sky darkness is Level.updateSkyBrightness with PyMC's weather (rain and thunder
strength are 0 or 1, handlers/play/weather.py) and the day time. Mth.cos uses the same
65536-entry float sine table as vanilla, so the power matches vanilla's at each time.
PyMC only has the overworld, which has sky light.

Detectors are found in the chunks loaded by players (block entities tick in all loaded
chunks within simulation distance; PyMC uses "loaded by a player" for that), with a
per-chunk cache (world/block_index.py) that world edits drop.
"""

from __future__ import annotations

import math
import struct
from functools import lru_cache

from .block_index import ChunkBlockIndex, player_chunks

DETECTOR = "minecraft:daylight_detector"
INTERVAL = 20
SCANS_PER_TICK = 16     # chunks scanned per tick (the rest wait for a later tick)


def f32(x: float) -> float:
    """Round to a Java float."""
    return struct.unpack("f", struct.pack("f", x))[0]


_PI_F = f32(math.pi)
_TAU_F = f32(math.pi * 2)


@lru_cache(maxsize=1)
def _sin_table() -> tuple[float, ...]:
    """Mth.SIN: (float) Math.sin(i * PI * 2 / 65536)."""
    return tuple(f32(math.sin(i * math.pi * 2.0 / 65536.0)) for i in range(65536))


def mth_cos(value: float) -> float:
    """Mth.cos(float): SIN[(int) (value * 10430.378F + 16384.0F) & 65535]."""
    index = int(f32(f32(f32(value) * f32(10430.378)) + 16384.0))
    return _sin_table()[index & 65535]


def time_of_day(day_time: int) -> float:
    """DimensionType.timeOfDay (overworld): 0 at noon, 0.5 at midnight."""
    d0 = day_time / 24000.0 - 0.25
    d0 -= math.floor(d0)                                   # Mth.frac
    d1 = 0.5 - math.cos(d0 * math.pi) / 2.0
    return f32(f32(d0 * 2.0 + d1) / f32(3.0))


def sun_angle(day_time: int) -> float:
    """Level.getSunAngle: timeOfDay * (float) (PI * 2)."""
    return f32(time_of_day(day_time) * _TAU_F)


def sky_darken(day_time: int, rain: float, thunder: float) -> int:
    """Level.updateSkyBrightness."""
    d0 = 1.0 - f32(f32(rain) * 5.0) / 16.0
    d1 = 1.0 - f32(f32(thunder) * 5.0) / 16.0
    d2 = 0.5 + 2.0 * min(max(mth_cos(f32(time_of_day(day_time) * _TAU_F)), -0.25), 0.25)
    return int((1.0 - d2 * d0 * d1) * 11.0)


def signal_for(sky_light: int, day_time: int, rain: float, thunder: float, inverted: bool) -> int:
    """DaylightDetectorBlock.updateSignalStrength: the power the detector should have."""
    i = sky_light - sky_darken(day_time, rain, thunder)
    angle = sun_angle(day_time)
    if inverted:
        i = 15 - i
    elif i > 0:
        target = 0.0 if angle < _PI_F else _TAU_F
        angle = f32(angle + f32(f32(target - angle) * f32(0.2)))
        i = math.floor(f32(f32(i) * mth_cos(angle)) + 0.5)    # Math.round(float)
    return min(max(i, 0), 15)


def _weather(server) -> tuple[float, float]:
    from handlers.play.weather import rain_strength, thunder_strength
    weather = getattr(server, "weather", "clear")
    return rain_strength(weather), thunder_strength(weather)


def _day_time(server) -> int:
    manager = getattr(server, "_time_manager", None)
    if manager is not None:
        return int(manager.day_time_total)
    return int(getattr(server, "world_time", 0))


def _sky_light(server, x, y, z, stamp) -> int:
    from .spawning import _light_at
    light = _light_at(server, x, y, z, stamp)
    return 0 if light is None else light[1]


def _name_props(state):
    from .chunk_io import STATE_ID_TO_BLOCK
    return STATE_ID_TO_BLOCK.get(state or 0, ("minecraft:air", {}))


def update_signal_strength(server, x, y, z, state, stamp: int = 0) -> int | None:
    """Set the detector's power (flag 3) when it changed. The new state, or None."""
    name, props = _name_props(state)
    if name != DETECTOR:
        return None
    rain, thunder = _weather(server)
    power = signal_for(_sky_light(server, x, y, z, stamp), _day_time(server), rain, thunder,
                       props.get("inverted") == "true")
    if int(props.get("power", "0")) == power:
        return None
    from .editing import set_world_block
    from .rs.core import with_props
    new = with_props(state, power=str(power))
    set_world_block(server, x, y, z, new, flags=3, by_player=False)
    return new


_INDEX = ChunkBlockIndex("daylight_detector", (DETECTOR,))


def invalidate(server, cx: int, cz: int) -> None:
    _INDEX.invalidate(server, cx, cz)


async def tick(server, game_time: int) -> None:
    """Every 20 game ticks: updateSignalStrength for each detector in a loaded chunk."""
    server.__dict__["_daylight_stamp"] = game_time
    if game_time % INTERVAL != 0:
        return
    storage = getattr(server, "world_storage", None)
    if storage is None:
        return
    changes = []
    scans = 0
    for cx, cz in player_chunks(server):
        rescan = _INDEX.stale(server, cx, cz, game_time) and scans < SCANS_PER_TICK
        if rescan:
            scans += 1
        positions = _INDEX.positions(server, cx, cz, game_time, rescan=rescan)
        for x, y, z in positions or ():
            from .editing import get_world_block
            state = get_world_block(server, x, y, z)
            new = update_signal_strength(server, x, y, z, state, game_time)
            if new is not None:
                changes.append((x, y, z, new))
    if changes:
        from handlers.play.blocks import _broadcast_block_changes
        await _broadcast_block_changes(server, changes)


def may_build(conn) -> bool:
    """Player.mayBuild: not in adventure mode (spectators never get here)."""
    return getattr(conn, "gamemode", "survival") not in ("adventure", "spectator")


class DaylightDetectorBehavior:
    """DaylightDetectorBlock.useWithoutItem: flip ``inverted`` (flag 2), then update the power."""

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        if not may_build(conn):
            return False
        from .editing import get_world_block, set_world_block
        state = get_world_block(server, x, y, z)
        name, props = _name_props(state)
        if name != DETECTOR:
            return False
        from .rs.core import with_props
        flipped = with_props(state, inverted="false" if props.get("inverted") == "true" else "true")
        set_world_block(server, x, y, z, flipped, flags=2, by_player=False)
        from .vibrations import post_at_block
        post_at_block(server, "block_change", (x, y, z), conn, flipped)
        final = update_signal_strength(server, x, y, z, flipped, server.__dict__.get("_daylight_stamp", 0)) or flipped
        from handlers.play.blocks import _broadcast_block_change
        await _broadcast_block_change(server, x, y, z, final)
        return True

    def is_interactive(self) -> bool:
        return True


def register(behaviors: dict) -> None:
    from .block_behavior import BlockBehavior
    behaviors[DETECTOR] = type("DaylightDetector", (DaylightDetectorBehavior, BlockBehavior), {})()
