# ============================================================
# PyMC - 玩家实体可见性
# 玩家实体的生成、移动转发和头部旋转同步
# ============================================================

"""
玩家互相可见性同步。

包括:
  - send_player_spawn: 向观察者生成玩家实体 (Spawn Entity + Set Entity Data)
  - sync_player_visibility: 入服时双向生成所有在线玩家
  - relay_player_movement: 将玩家移动/视角转发给视距内的其他玩家
    (Entity Teleport + Rotate Head, 经网络优化器限频)

协议说明 (1.21.1, 协议 767):
  - Spawn Entity (0x01): 玩家实体类型 ID = 128
    (来源: PrismarineJS/minecraft-data pc/1.20.5 entities.json,
     dataPaths 将 1.21/1.21.1 映射到该注册表)
  - Set Entity Data (0x57): 玩家皮肤层 metadata (index 17, byte)
  - Rotate Head (0x47): 头部朝向
  - Entity Teleport (0x70): 位置与身体朝向 (ID 走 packet_map)

限制: 仅原生 1.21.1 路径 (version_handler 为 None 的客户端)。
旧版本客户端的玩家实体生成需要各版本独立的 Spawn Player 包,
当前跳过,不影响其它功能。
"""

import logging

from protocol.data_types import (
    write_varint, write_double, write_short,
    write_uuid, write_angle, write_ubyte,
)
from protocol.packet_map import get_clientbound_packet
from network.connection import Connection

logger = logging.getLogger("PyMC.玩家")

# --- 1.21.1 (协议 767) 客户端包 ID ---
SPAWN_ENTITY_PID = 0x01
SET_ENTITY_DATA_PID = 0x58   # entity_metadata (NOT 0x57 — that was entity_velocity!)
ROTATE_HEAD_PID = 0x48      # entity_head_rotation (NOT 0x47 — that was respawn!)

# minecraft:player 实体类型 ID (1.21.1 注册表)
PLAYER_ENTITY_TYPE = 128

# 玩家 metadata: 皮肤层 (index 17, Byte, 0x7F = 全部显示)
SKIN_PARTS_INDEX = 17
SKIN_PARTS_ALL = 0x7F


def _supports_player_spawn(conn: Connection) -> bool:
    """仅原生 1.21.1 协议路径支持玩家实体生成。"""
    return getattr(conn, "protocol_version", 767) == 767


def build_spawn_player_payload(player: Connection) -> bytes:
    """构建 Spawn Entity (玩家) 数据包负载。"""
    payload = bytearray()
    payload.extend(write_varint(player.entity_id))
    payload.extend(write_uuid(player.uuid))
    payload.extend(write_varint(PLAYER_ENTITY_TYPE))
    payload.extend(write_double(player.x))
    payload.extend(write_double(player.y))
    payload.extend(write_double(player.z))
    payload.extend(write_angle(player.pitch))
    payload.extend(write_angle(player.yaw))
    payload.extend(write_angle(player.yaw))  # head yaw
    payload.extend(write_varint(0))          # data
    payload.extend(write_short(0))           # velocity X
    payload.extend(write_short(0))           # velocity Y
    payload.extend(write_short(0))           # velocity Z
    return bytes(payload)


# 实体 metadata: index 0 = 状态标志 (Byte), index 6 = 姿势 (Pose)
ENTITY_FLAG_ON_FIRE = 0x01
ENTITY_FLAG_SNEAKING = 0x02
ENTITY_FLAG_SPRINTING = 0x08
POSE_STANDING = 0
POSE_SNEAKING = 5
METADATA_TYPE_BYTE = 0
METADATA_TYPE_POSE = 21


def player_entity_flags(player: Connection) -> int:
    flags = 0
    if getattr(player, "fire_ticks", 0) > 0:
        flags |= ENTITY_FLAG_ON_FIRE
    if getattr(player, "sneaking", False):
        flags |= ENTITY_FLAG_SNEAKING
    if getattr(player, "sprinting", False):
        flags |= ENTITY_FLAG_SPRINTING
    return flags


def build_player_metadata_payload(player: Connection) -> bytes:
    """
    构建 Set Entity Data 负载:
      index 0  状态标志 (着火/潜行/疾跑)
      index 6  姿势 (站立/潜行)
      index 8  正在使用物品 (进食/喝)
      index 17 皮肤层 (来自客户端设置, 披风/帽子/袖子等)
    """
    payload = bytearray()
    payload.extend(write_varint(player.entity_id))
    payload.extend(write_ubyte(0))
    payload.extend(write_varint(METADATA_TYPE_BYTE))
    payload.extend(write_ubyte(player_entity_flags(player)))
    payload.extend(write_ubyte(6))
    payload.extend(write_varint(METADATA_TYPE_POSE))
    payload.extend(write_varint(
        POSE_SNEAKING if getattr(player, "sneaking", False) else POSE_STANDING))
    from handlers.play.item_use import LIVING_FLAGS_INDEX, living_flags
    payload.extend(write_ubyte(LIVING_FLAGS_INDEX))
    payload.extend(write_varint(METADATA_TYPE_BYTE))
    payload.extend(write_ubyte(living_flags(player)))
    payload.extend(write_ubyte(SKIN_PARTS_INDEX))
    payload.extend(write_varint(METADATA_TYPE_BYTE))
    payload.extend(write_ubyte(getattr(player, "skin_parts", SKIN_PARTS_ALL) & 0x7F))
    from world.shoulders import entity_data, of
    if of(player) != [None, None]:
        payload.extend(entity_data(player))
    payload.extend(write_ubyte(0xFF))  # terminator
    return bytes(payload)


async def broadcast_player_metadata(server, player: Connection):
    """把玩家的姿态/皮肤层变化同步给能看到他的玩家。"""
    payload = build_player_metadata_payload(player)
    for observer in server.get_online_players():
        if observer is player or player.entity_id not in observer.tracked_players:
            continue
        await observer.send_packet(SET_ENTITY_DATA_PID, payload)


def build_equipment_payload(player: Connection) -> bytes | None:
    """构建 Set Equipment 负载 (主手/副手/护甲)。"""
    from world.inventory import encode_slot_entry
    inventory = getattr(player, "inventory_obj", None)
    if inventory is None:
        return None
    held = inventory.get_slot(int(getattr(player, "selected_hotbar_slot", 0)))
    entries = [
        (0, held),                       # main hand
        (1, inventory.get_slot(40)),     # off hand
        (2, inventory.get_slot(36)),     # boots
        (3, inventory.get_slot(37)),     # leggings
        (4, inventory.get_slot(38)),     # chestplate
        (5, inventory.get_slot(39)),     # helmet
    ]
    payload = bytearray(write_varint(player.entity_id))
    for i, (slot, item) in enumerate(entries):
        last = i == len(entries) - 1
        payload.append(slot | (0 if last else 0x80))
        payload.extend(encode_slot_entry(item))
    return bytes(payload)


async def broadcast_player_equipment(server, player: Connection, only: Connection | None = None):
    """同步玩家手持物品与护甲给其他玩家。"""
    payload = build_equipment_payload(player)
    if payload is None:
        return
    observers = [only] if only is not None else server.get_online_players()
    for observer in observers:
        if observer is player or player.entity_id not in observer.tracked_players:
            continue
        pid = get_clientbound_packet(observer.protocol_version, "entity_equipment")
        if pid is not None:
            await observer.send_packet(pid, payload)


async def broadcast_player_animation(server, player: Connection, animation: int):
    """Entity Animation: 0 = 挥动主手, 3 = 挥动副手。"""
    payload = write_varint(player.entity_id) + write_ubyte(animation)
    for observer in server.get_online_players():
        if observer is player or player.entity_id not in observer.tracked_players:
            continue
        pid = get_clientbound_packet(observer.protocol_version, "animation")
        if pid is not None:
            await observer.send_packet(pid, payload)


def build_rotate_head_payload(player: Connection) -> bytes:
    """构建 Rotate Head 数据包负载。"""
    payload = bytearray()
    payload.extend(write_varint(player.entity_id))
    payload.extend(write_angle(player.yaw))
    return bytes(payload)


async def send_player_spawn(observer: Connection, player: Connection):
    """
    向观察者生成一个玩家实体。

    必须在 Player Info Update 之后发送 (客户端需要列表项渲染皮肤)。
    """
    if not _supports_player_spawn(observer):
        return
    if player.entity_id in observer.tracked_players:
        return
    await observer.send_packet(SPAWN_ENTITY_PID, build_spawn_player_payload(player))
    await observer.send_packet(SET_ENTITY_DATA_PID, build_player_metadata_payload(player))
    observer.tracked_players.add(player.entity_id)
    equipment = build_equipment_payload(player)
    if equipment is not None:
        pid = get_clientbound_packet(observer.protocol_version, "entity_equipment")
        if pid is not None:
            await observer.send_packet(pid, equipment)
    vehicle = getattr(player, "vehicle", None)
    if vehicle is not None and vehicle.entity_id in observer.tracked_entities:
        from handlers.play.entities import build_passengers_payload
        pid = get_clientbound_packet(observer.protocol_version, "set_passengers")
        if pid is not None:
            await observer.send_packet(pid, build_passengers_payload(vehicle))


async def sync_player_visibility(server, new_conn: Connection):
    """
    入服时双向同步玩家实体:
      - 向新玩家生成所有已有玩家
      - 向所有已有玩家生成新玩家
    """
    for other in server.get_online_players():
        if other == new_conn:
            continue
        await send_player_spawn(new_conn, other)
        await send_player_spawn(other, new_conn)


def _player_within_tracking_range(player: Connection, observer: Connection,
                                  view_distance: int) -> bool:
    max_distance = (view_distance * 16) ** 2
    dx = player.x - observer.x
    dz = player.z - observer.z
    return dx * dx + dz * dz <= max_distance


async def relay_player_movement(server, moved: Connection, force: bool = False):
    """
    将玩家的位置和视角转发给视距内的其他玩家。

    经网络优化器限频 (network-movement-rate-hz, 默认 20Hz)。
    位置使用 Entity Teleport (简单可靠), 头部朝向使用 Rotate Head。
    """
    if not moved.username:
        return

    optimizer = getattr(server, "network_optimizer", None)
    if not force and optimizer is not None and not optimizer.should_send_movement(moved):
        return

    rotate_payload = build_rotate_head_payload(moved)

    for observer in server.get_online_players():
        if observer == moved or not observer.alive:
            continue
        if not _supports_player_spawn(observer):
            continue
        if moved.entity_id not in observer.tracked_players:
            continue
        if not _player_within_tracking_range(moved, observer, server.view_distance):
            continue

        teleport_pid = get_clientbound_packet(
            observer.protocol_version, "entity_teleport")

        # Entity Teleport: 位置 + 身体朝向
        payload = bytearray()
        payload.extend(write_varint(moved.entity_id))
        payload.extend(write_double(moved.x))
        payload.extend(write_double(moved.y))
        payload.extend(write_double(moved.z))
        payload.extend(write_angle(moved.yaw))
        payload.extend(write_angle(moved.pitch))
        payload.extend(b"\x01" if moved.on_ground else b"\x00")
        if teleport_pid is not None:
            await observer.send_packet(teleport_pid, bytes(payload))
        await observer.send_packet(ROTATE_HEAD_PID, rotate_payload)


async def remove_player_entity(observer: Connection, entity_id: int):
    """从观察者处移除玩家实体并清理跟踪状态。"""
    observer.tracked_players.discard(entity_id)
