# ============================================================
# PyMC - 玩家移动处理
# 处理位置/旋转/着地状态数据包
# ============================================================

"""
玩家移动数据包处理。

包括:
  - _handle_player_position (0x1C)
  - _handle_player_position_rotation (0x1D)
  - _handle_player_rotation (0x1E)
  - _handle_player_on_ground (0x1F)
  - _handle_confirm_teleportation (0x00)
  - _handle_keepalive (0x1A)
  - _handle_held_item_slot
"""

import struct
import logging
import time

from protocol.data_types import (
    read_varint, read_double, read_float,
)
from network.connection import Connection

logger = logging.getLogger("PyMC.移动")


# Vanilla limits for movement packets: positions outside these, or not finite, kick
# the player ("Illegal position"); a move of more than 10 blocks in one packet is
# refused and the player is put back ("moved too quickly").
MAX_HORIZONTAL = 3.0e7
MAX_VERTICAL = 2.0e7
MAX_MOVE_SQUARED = 100.0


def _valid_position(x: float, y: float, z: float) -> bool:
    import math
    return (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)
            and abs(x) <= MAX_HORIZONTAL and abs(z) <= MAX_HORIZONTAL and abs(y) <= MAX_VERTICAL)


def _valid_rotation(yaw: float, pitch: float) -> bool:
    import math
    return math.isfinite(yaw) and math.isfinite(pitch)


async def _kick_invalid_movement(conn: Connection):
    from protocol.text import translate
    logger.warning(f"{conn.username} sent an invalid movement packet")
    await conn.disconnect(translate("multiplayer.disconnect.invalid_player_movement"))


async def _moved_too_quickly(conn: Connection, x: float, y: float, z: float) -> bool:
    """True (and the player is put back) when one packet moves the player too far."""
    if getattr(conn, "gamemode", "") == "spectator":
        return False
    dx, dy, dz = x - conn.x, y - conn.y, z - conn.z
    if dx * dx + dy * dy + dz * dz <= MAX_MOVE_SQUARED:
        return False
    logger.warning(f"{conn.username} moved too quickly! {dx:.3f},{dy:.3f},{dz:.3f}")
    from handlers.play.join import _send_synchronize_position
    await _send_synchronize_position(conn)
    return True


def _handle_confirm_teleportation(conn: Connection, payload: bytes):
    """处理 Confirm Teleportation (0x00)。"""
    teleport_id, _ = read_varint(payload, 0)
    logger.debug(f"{conn.username} 确认传送 ID={teleport_id}")


def _handle_keepalive(conn: Connection, payload: bytes):
    """Validate a Keep Alive response and record round-trip latency."""
    if len(payload) < 8:
        return False
    keepalive_id = struct.unpack('>q', payload[:8])[0]
    if not conn.keepalive_pending or keepalive_id != conn.keepalive_id:
        logger.warning(
            f"{conn.username} returned unexpected KeepAlive ID {keepalive_id}"
        )
        return False
    conn.keepalive_pending = False
    conn.keepalive_rtt_ms = max(
        0.0, (time.monotonic() - conn.keepalive_sent_at) * 1000.0
    )
    logger.debug(
        f"{conn.username} KeepAlive response: {keepalive_id} "
        f"({conn.keepalive_rtt_ms:.1f}ms)"
    )
    return True


def _read_movement_on_ground(payload: bytes, offset: int) -> tuple[bool, int]:
    """
    读取 1.21.1 的 MovementFlags。

    低位 bit 0 表示 on_ground，其它位保留给水平碰撞等状态。
    旧协议这里是单独 boolean，1.21.1 已改成 flags。
    """
    if offset >= len(payload):
        return False, offset
    flags = payload[offset]
    return (flags & 0x01) != 0, offset + 1


async def _handle_player_position(conn: Connection, payload: bytes, server):
    """处理 Player Position (0x1C)。"""
    if len(payload) < 25:  # 3*double + byte
        return
    offset = 0
    x, offset = read_double(payload, offset)
    y, offset = read_double(payload, offset)
    z, offset = read_double(payload, offset)
    on_ground, offset = _read_movement_on_ground(payload, offset)
    if not _valid_position(x, y, z):
        await _kick_invalid_movement(conn)
        return
    if await _moved_too_quickly(conn, x, y, z):
        return

    from handlers.play.join import _update_player_motion_state
    await _update_player_motion_state(conn, y, on_ground, server)
    conn.x = x
    conn.y = y
    conn.z = z
    conn.on_ground = on_ground
    from handlers.play.chunks import _schedule_chunk_stream_update
    _schedule_chunk_stream_update(conn, server)
    from handlers.play.players import relay_player_movement
    await relay_player_movement(server, conn)
    await _notify_block_inside(conn, server)


async def _handle_player_position_rotation(conn: Connection, payload: bytes,
                                            server):
    """处理 Player Position and Rotation (0x1D)。"""
    if len(payload) < 33:  # 3*double + 2*float + byte
        return
    offset = 0
    x, offset = read_double(payload, offset)
    y, offset = read_double(payload, offset)
    z, offset = read_double(payload, offset)
    yaw, offset = read_float(payload, offset)
    pitch, offset = read_float(payload, offset)
    on_ground, offset = _read_movement_on_ground(payload, offset)
    if not _valid_position(x, y, z) or not _valid_rotation(yaw, pitch):
        await _kick_invalid_movement(conn)
        return
    if await _moved_too_quickly(conn, x, y, z):
        return

    from handlers.play.join import _update_player_motion_state
    await _update_player_motion_state(conn, y, on_ground, server)
    conn.x = x
    conn.y = y
    conn.z = z
    conn.yaw = yaw
    conn.pitch = pitch
    conn.on_ground = on_ground
    from handlers.play.chunks import _schedule_chunk_stream_update
    _schedule_chunk_stream_update(conn, server)
    from handlers.play.players import relay_player_movement
    await relay_player_movement(server, conn)
    await _notify_block_inside(conn, server)


async def _handle_player_rotation(conn: Connection, payload: bytes, server):
    """处理 Player Rotation (0x1E)。"""
    if len(payload) < 9:  # 2*float + byte
        return
    offset = 0
    yaw, offset = read_float(payload, offset)
    pitch, offset = read_float(payload, offset)
    on_ground, offset = _read_movement_on_ground(payload, offset)
    if not _valid_rotation(yaw, pitch):
        await _kick_invalid_movement(conn)
        return

    from handlers.play.join import _update_player_motion_state
    await _update_player_motion_state(conn, conn.y, on_ground, server)
    conn.yaw = yaw
    conn.pitch = pitch
    conn.on_ground = on_ground
    from handlers.play.players import relay_player_movement
    await relay_player_movement(server, conn)
    await _notify_block_inside(conn, server)


async def _handle_player_on_ground(conn: Connection, payload: bytes, server):
    """处理 Player On Ground (0x1F / StatusOnly)。"""
    on_ground, _ = _read_movement_on_ground(payload, 0)
    from handlers.play.join import _update_player_motion_state
    await _update_player_motion_state(conn, conn.y, on_ground, server)
    conn.on_ground = on_ground


def _handle_held_item_slot(conn: Connection, payload: bytes):
    """处理热键栏选中槽位。"""
    if len(payload) < 2:
        return
    slot = struct.unpack_from(">h", payload, 0)[0]
    if 0 <= slot < 9:
        conn.selected_hotbar_slot = slot


CONTAINER_RANGE_SQUARED = 64.0   # vanilla stillValid: 8 blocks from the block's centre


async def _check_open_container(conn: Connection, server):
    """Close a block's window when the player walks more than 8 blocks away (vanilla)."""
    pos = getattr(conn, "_open_container_pos", None)
    window = getattr(conn, "_open_window_id", None)
    if pos is None or window is None:
        return
    dx = conn.x - (pos[0] + 0.5)
    dy = conn.y - (pos[1] + 0.5)
    dz = conn.z - (pos[2] + 0.5)
    if dx * dx + dy * dy + dz * dz <= CONTAINER_RANGE_SQUARED:
        return
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "close_window")
    if pid is not None:
        body = write_varint(window) if conn.protocol_version >= 768 else write_ubyte(window & 0xFF)
        await conn.send_packet(pid, body)
    from handlers.play import _handle_close_container
    await _handle_close_container(conn, write_varint(window), server)


async def _notify_block_inside(conn: Connection, server):
    """Pressure plates and similar: tell the redstone engine which block the player stands in."""
    await _check_open_container(conn, server)
    engine = getattr(server, "redstone_engine", None)
    if engine is None or getattr(conn, "gamemode", "") == "spectator":
        return
    import math
    cell = (math.floor(conn.x), math.floor(conn.y), math.floor(conn.z))
    if getattr(conn, "_redstone_cell", None) == cell:
        return
    conn._redstone_cell = cell
    engine.on_entity_move(*cell)
    if hasattr(server, "flush_redstone_output"):
        await server.flush_redstone_output()

