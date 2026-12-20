# ============================================================
# PyMC - 区块数据发送
# 处理区块数据包的构建和发送
# ============================================================

"""
区块数据包构建与发送。

包括:
  - 区块数据包构建 (_send_chunk_data, _send_chunk_data_terrain)
  - 光照数据构建 (_build_chunk_light_data)
  - 预生成区块发送 (_send_prebuilt_chunk)
  - 批量区块发送 (_send_chunk_batch, _send_chunk_results_streamed)
  - 延迟区块发送 (_send_deferred_chunks)
  - 动态区块流式补发 (_stream_chunks_around_player)
  - 区块坐标排序 (_sorted_chunk_coords)
"""

import asyncio
import logging
import math
import time
import threading
from collections import OrderedDict

from protocol.data_types import (
    write_varint, write_int, write_long,
)
from protocol.nbt import encode_nbt, NbtLongArray
from network.connection import Connection
from world.chunk import (
    build_chunk_column_from_terrain, build_heightmap_from_terrain,
    build_flat_chunk_column, build_heightmap_data,
)
from world.terrain import TerrainGenerator

logger = logging.getLogger("PyMC.区块")

CHUNK_STREAM_BATCH_SIZE = 32


def _sorted_chunk_coords(center_cx: int, center_cz: int, view_distance: int) -> list[tuple[int, int]]:
    """按与出生点区块的 Chebyshev 距离从近到远排序。"""
    coords = [
        (cx, cz)
        for cx in range(center_cx - view_distance, center_cx + view_distance + 1)
        for cz in range(center_cz - view_distance, center_cz + view_distance + 1)
    ]
    coords.sort(key=lambda pos: (max(abs(pos[0] - center_cx), abs(pos[1] - center_cz)),
                                 abs(pos[0] - center_cx) + abs(pos[1] - center_cz),
                                 pos[0], pos[1]))
    return coords


async def _send_chunk_data(conn: Connection, chunk_x: int, chunk_z: int):
    """
    发送 Chunk Data and Update Light 数据包 (0x27)。
    (平坦世界版本)
    """
    payload = bytearray()

    # Chunk X, Z (Int)
    payload.extend(write_int(chunk_x))
    payload.extend(write_int(chunk_z))

    # Heightmaps (NBT Compound)
    heightmap_longs = build_heightmap_data()
    heightmap_nbt = {
        "MOTION_BLOCKING": NbtLongArray(heightmap_longs),
        "WORLD_SURFACE": NbtLongArray(heightmap_longs),
    }
    payload.extend(encode_nbt(heightmap_nbt, with_type=True))

    # Chunk Data (Byte Array: VarInt 长度 + 数据)
    chunk_data = build_flat_chunk_column()
    payload.extend(write_varint(len(chunk_data)))
    payload.extend(chunk_data)

    # Block Entities (VarInt 数量 = 0)
    payload.extend(write_varint(0))

    # --- 光照数据 ---
    all_bits = (1 << 26) - 1
    # Sky Light bitmask: all 26 sections have sky light
    payload.extend(write_varint(1))
    payload.extend(write_long(all_bits))
    # Block Light bitmask: no block light sections
    payload.extend(write_varint(0))
    # Empty Sky Light bitmask: no empty sky sections
    payload.extend(write_varint(0))
    # Empty Block Light bitmask: all 26 sections are empty
    payload.extend(write_varint(1))
    payload.extend(write_long(all_bits))

    # Sky Light Arrays
    # Sky Light Arrays: all 26 sections fully lit
    sky_light_section = bytes([0xFF] * 2048)
    light_section_count = 26
    payload.extend(write_varint(light_section_count))
    for _ in range(light_section_count):
        payload.extend(write_varint(2048))
        payload.extend(sky_light_section)

    # Block Light Arrays: no block light sections (empty)
    payload.extend(write_varint(0))

    await conn.send_packet(0x27, bytes(payload))


async def _send_chunk_data_terrain(conn: Connection, chunk_x: int, chunk_z: int, terrain: TerrainGenerator):
    """
    使用噪声地形生成器发送 Chunk Data and Update Light 数据包 (0x27)。
    """
    payload = bytearray()

    # Chunk X, Z (Int)
    payload.extend(write_int(chunk_x))
    payload.extend(write_int(chunk_z))

    # 生成地形数据
    chunk_blocks = terrain.generate_chunk(chunk_x, chunk_z)

    # Heightmaps
    heightmap_longs = build_heightmap_from_terrain(chunk_blocks)
    heightmap_nbt = {
        "MOTION_BLOCKING": NbtLongArray(heightmap_longs),
        "WORLD_SURFACE": NbtLongArray(heightmap_longs),
    }
    payload.extend(encode_nbt(heightmap_nbt, with_type=True))

    # Chunk Data
    chunk_data = build_chunk_column_from_terrain(chunk_blocks)
    payload.extend(write_varint(len(chunk_data)))
    payload.extend(chunk_data)

    # Block Entities
    payload.extend(write_varint(0))

    # --- 光照数据 ---
    all_bits = (1 << 26) - 1
    # Sky Light bitmask
    payload.extend(write_varint(1))
    payload.extend(write_long(all_bits))
    # Block Light bitmask
    payload.extend(write_varint(0))
    # Empty Sky Light bitmask
    payload.extend(write_varint(0))
    # Empty Block Light bitmask
    payload.extend(write_varint(1))
    payload.extend(write_long(all_bits))

    # Sky Light Arrays
    sky_light_section = bytes([0xFF] * 2048)
    light_section_count = 26
    payload.extend(write_varint(light_section_count))
    for _ in range(light_section_count):
        payload.extend(write_varint(2048))
        payload.extend(sky_light_section)

    # Block Light Arrays: none
    payload.extend(write_varint(0))

    await conn.send_packet(0x27, bytes(payload))


def _build_chunk_light_data(chunk_blocks: list[list[list[int]]]) -> tuple[int, int, int, int, list[bytes], list[bytes]]:
    """
    为 24 个世界 section + 上下边界构建光照数据 (天空光 + 方块光)。
    实际计算见 world.lighting。
    """
    from world.lighting import build_light_sections
    return build_light_sections(chunk_blocks)


_PAYLOAD_CACHE: "OrderedDict[tuple[int, int], tuple[bytes, bytes]]" = OrderedDict()
_PAYLOAD_CACHE_LOCK = threading.Lock()
_PAYLOAD_CACHE_SIZE = 512


def build_native_chunk_payload(chunk_x: int, chunk_z: int,
                               motion_blocking: list[int], world_surface: list[int],
                               chunk_data: bytes, chunk_blocks: list[list[list[int]]]) -> bytes:
    """
    Cached wrapper: the section bytes fully determine blocks, light and
    heightmaps, so an identical ``chunk_data`` means an identical payload.
    """
    key = (chunk_x, chunk_z)
    with _PAYLOAD_CACHE_LOCK:
        cached = _PAYLOAD_CACHE.get(key)
        if cached is not None and cached[0] == chunk_data:
            _PAYLOAD_CACHE.move_to_end(key)
            return cached[1]
    payload = _build_native_chunk_payload(chunk_x, chunk_z, motion_blocking, world_surface,
                                          chunk_data, chunk_blocks)
    with _PAYLOAD_CACHE_LOCK:
        _PAYLOAD_CACHE[key] = (chunk_data, payload)
        _PAYLOAD_CACHE.move_to_end(key)
        while len(_PAYLOAD_CACHE) > _PAYLOAD_CACHE_SIZE:
            _PAYLOAD_CACHE.popitem(last=False)
    return payload


def _build_native_chunk_payload(chunk_x: int, chunk_z: int,
                                motion_blocking: list[int], world_surface: list[int],
                                chunk_data: bytes, chunk_blocks: list[list[list[int]]]) -> bytes:
    """
    组装 1.21.1 的 Chunk Data and Update Light 负载。

    光照计算是纯 Python 的重活, 调用方应在工作线程里执行本函数,
    不要放在事件循环 (游戏刻) 上。
    """
    payload = bytearray()

    # Chunk X, Z (Int)
    payload.extend(write_int(chunk_x))
    payload.extend(write_int(chunk_z))

    # Heightmaps (NBT Compound)
    heightmap_nbt = {
        "MOTION_BLOCKING": NbtLongArray(motion_blocking),
        "WORLD_SURFACE": NbtLongArray(world_surface),
    }
    payload.extend(encode_nbt(heightmap_nbt, with_type=True))

    # Chunk Data
    payload.extend(write_varint(len(chunk_data)))
    payload.extend(chunk_data)

    # Block Entities (无)
    payload.extend(write_varint(0))

    # --- 光照数据 ---
    sky_mask, block_mask, empty_sky_mask, empty_block_mask, sky_arrays, block_arrays = (
        _build_chunk_light_data(chunk_blocks)
    )

    def _write_bitset(mask: int):
        """Write a BitSet: VarInt(0) if mask==0, else VarInt(1)+Long(mask)."""
        if mask:
            payload.extend(write_varint(1))
            payload.extend(write_long(mask))
        else:
            payload.extend(write_varint(0))

    _write_bitset(sky_mask)
    _write_bitset(block_mask)
    _write_bitset(empty_sky_mask)
    _write_bitset(empty_block_mask)

    payload.extend(write_varint(len(sky_arrays)))
    for sky_light_section in sky_arrays:
        payload.extend(write_varint(2048))
        payload.extend(sky_light_section)

    payload.extend(write_varint(len(block_arrays)))
    for block_light_section in block_arrays:
        payload.extend(write_varint(2048))
        payload.extend(block_light_section)

    return bytes(payload)


async def _send_prebuilt_chunk(conn: Connection, chunk_x: int, chunk_z: int,
                                motion_blocking: list[int], world_surface: list[int],
                                chunk_data: bytes, chunk_blocks: list[list[list[int]]],
                                payload: bytes | None = None):
    """
    发送已预生成的区块数据包。
    ``payload`` 为预先在线程池中组装好的负载; 未提供时在线程池中现算。
    """
    if conn.version_handler is not None and conn.protocol_version < 767:
        # For older versions, we may need to re-encode the chunk data
        await _send_versioned_chunk(conn, chunk_x, chunk_z,
                                     motion_blocking, world_surface,
                                     chunk_data, chunk_blocks)
        return

    if payload is None:
        payload = await asyncio.get_running_loop().run_in_executor(
            None, build_native_chunk_payload, chunk_x, chunk_z,
            motion_blocking, world_surface, chunk_data, chunk_blocks)

    chunk_pid = conn.version_handler.get_packet_id("chunk_data") if conn.version_handler else 0x27
    if chunk_pid is not None:
        await conn.send_packet(chunk_pid, payload)
        # the chunk packet's block entity list is empty: sign text and pot items follow it
        from world.block_entities import send_chunk_block_entities
        await send_chunk_block_entities(conn, chunk_x, chunk_z)


async def _send_versioned_chunk(conn: Connection, chunk_x: int, chunk_z: int,
                                 motion_blocking: list[int], world_surface: list[int],
                                 native_chunk_data: bytes, chunk_blocks: list[list[list[int]]]):
    """
    Send chunk data using the version-specific format for older clients.
    This handles the translation from 384-height to 256-height for pre-1.17 clients.
    """
    handler = conn.version_handler

    # Build version-specific chunk data
    versioned_chunk_data = handler.build_chunk_data_for_version(chunk_blocks)
    versioned_heightmap = handler.build_heightmap_for_version(chunk_blocks)

    # Build the chunk packet using the version handler
    packet_data = handler.build_chunk_packet(
        chunk_x, chunk_z,
        versioned_chunk_data,
        versioned_heightmap,
        chunk_blocks=chunk_blocks,
    )

    chunk_pid = handler.get_packet_id("chunk_data")
    if chunk_pid is not None:
        await conn.send_packet(chunk_pid, packet_data)


async def _send_chunk_batch(conn: Connection, chunk_results):
    """发送一批区块 (Chunk Batch Start / 区块... / Chunk Batch Finished)。"""
    if not chunk_results or not conn.alive:
        return

    native = not (conn.version_handler is not None and conn.protocol_version < 767)
    payloads = None
    if native:
        # 光照 + 负载组装放到工作线程, 避免阻塞游戏刻
        def _build_all():
            return [build_native_chunk_payload(*record) for record in chunk_results]
        payloads = await asyncio.get_running_loop().run_in_executor(None, _build_all)
        if not conn.alive:
            return
        await conn.send_packet(0x0D, b'')

    for index, (cx, cz, motion_blocking, world_surface, chunk_data, chunk_blocks) in enumerate(chunk_results):
        if not conn.alive:
            break
        await _send_prebuilt_chunk(
            conn, cx, cz, motion_blocking, world_surface, chunk_data, chunk_blocks,
            payload=payloads[index] if payloads is not None else None,
        )
    if native:
        await conn.send_packet(0x0C, write_varint(len(chunk_results)))


async def _send_chunk_results_streamed(conn: Connection, chunk_results,
                                       batch_size: int = CHUNK_STREAM_BATCH_SIZE):
    """将大量区块按小批次流式发送，减少客户端一次性吃包压力。"""
    if not chunk_results or not conn.alive:
        return

    for index in range(0, len(chunk_results), batch_size):
        if not conn.alive:
            break
        batch = chunk_results[index:index + batch_size]
        await _send_chunk_batch(conn, batch)
        await asyncio.sleep(0)


PROGRESSIVE_BATCH_SIZE = 32


async def _load_and_send_progressively(conn: Connection, server, chunk_coords,
                                       still_wanted=None) -> int:
    """
    Generate/load and send chunks in small batches, nearest first, so the
    client fills in its view ring by ring instead of waiting for the whole
    view distance. ``still_wanted()`` returning False stops early (the player
    moved on). Returns how many chunks were sent.
    """
    loop = asyncio.get_running_loop()
    batches = [
        chunk_coords[index:index + PROGRESSIVE_BATCH_SIZE]
        for index in range(0, len(chunk_coords), PROGRESSIVE_BATCH_SIZE)
    ]

    def _start(batch):
        batch = [coord for coord in batch if coord not in conn.loaded_chunks]
        if not batch:
            return None
        return loop.run_in_executor(None, lambda: server.generate_chunk_results(batch)[0])

    sent = 0
    pending = _start(batches[0]) if batches else None
    for next_index in range(1, len(batches) + 1):
        current, pending = pending, None
        if not conn.alive or (still_wanted is not None and not still_wanted()):
            if current is not None:
                await current  # let the worker finish its writes before returning
            break
        # pipeline: the next batch is generated while this one is sent
        if next_index < len(batches):
            pending = _start(batches[next_index])
        if current is None:
            continue
        results = await current
        if not conn.alive:
            break
        await _send_chunk_results_streamed(conn, results)
        conn.loaded_chunks.update((cx, cz) for cx, cz, *_ in results)
        sent += len(results)
    if pending is not None:
        await pending
    return sent


async def _send_deferred_chunks(conn: Connection, server, chunk_coords, total_count: int):
    """后台发送出生点外圈区块 (由近到远分批生成并发送)。"""
    if not conn.alive or not chunk_coords:
        return

    start = time.time()
    center = conn.chunk_center
    sent = await _load_and_send_progressively(
        conn, server, list(chunk_coords),
        still_wanted=lambda: conn.chunk_center == center)
    logger.debug(
        f"已向 {conn.username} 补发远距离区块 {sent} 个 "
        f"(总计 {total_count} 个, 用时 {time.time() - start:.1f}s)"
    )


async def _unload_distant_chunks(conn: Connection, desired_coords: set, server):
    """卸载玩家视距外的区块，防止客户端内存溢出导致不渲染新方块。"""
    chunks_to_unload = [coord for coord in conn.loaded_chunks if coord not in desired_coords]
    if not chunks_to_unload:
        return

    unload_pid = 0x21  # Unload Chunk (1.21.1)
    for cx, cz in chunks_to_unload:
        if not conn.alive:
            break
        payload = bytearray()
        payload.extend(write_int(cx))
        payload.extend(write_int(cz))
        await conn.send_packet(unload_pid, bytes(payload))
    conn.loaded_chunks.intersection_update(desired_coords)


async def _stream_chunks_around_player(conn: Connection, server):
    """在玩家跨区块移动时，继续补发新进入视距的区块。"""
    while conn.alive:
        center_cx = math.floor(conn.x) >> 4
        center_cz = math.floor(conn.z) >> 4
        if conn.chunk_center == (center_cx, center_cz):
            return

        conn.chunk_center = (center_cx, center_cz)
        from handlers.play.join import _send_center_chunk
        await _send_center_chunk(conn, center_cx, center_cz)

        from handlers.play.join import effective_view_distance
        view_distance = effective_view_distance(conn, server)
        desired_coords = set(_sorted_chunk_coords(center_cx, center_cz, view_distance))

        # Unload chunks that are now outside view distance
        await _unload_distant_chunks(conn, desired_coords, server)

        missing_coords = [
            coord for coord in _sorted_chunk_coords(center_cx, center_cz, view_distance)
            if coord not in conn.loaded_chunks
        ]
        if not missing_coords:
            continue

        start = time.time()
        logger.debug(
            f"玩家 {conn.username} 进入新区块中心 {center_cx},{center_cz}，"
            f"正在补发 {len(missing_coords)} 个新区块..."
        )

        current = (center_cx, center_cz)
        sent = await _load_and_send_progressively(
            conn, server, missing_coords,
            # moved into another chunk: stop and re-plan around the new center
            still_wanted=lambda: (math.floor(conn.x) >> 4, math.floor(conn.z) >> 4) == current)
        if not conn.alive:
            return

        logger.debug(
            f"已向 {conn.username} 动态补发新区块 {sent} 个 "
            f"(中心={center_cx},{center_cz}, 用时 {time.time() - start:.1f}s)"
        )


def _schedule_chunk_stream_update(conn: Connection, server):
    """串行调度区块流式补发，避免玩家连续移动时重复并发补块。"""
    if not conn.alive:
        return
    if conn.chunk_stream_task is not None and not conn.chunk_stream_task.done():
        return
    conn.chunk_stream_task = asyncio.create_task(_stream_chunks_around_player(conn, server))
