# ============================================================
# PyMC - 实体管理数据包
# 处理实体的生成、传送和移除
# ============================================================

"""
实体相关的数据包构建与发送。

包括:
  - _send_entity_teleport
  - _send_entity_remove / build_remove_entities
  - _send_experience_orb_spawn
  - _send_generic_entity_spawn
  - _send_visible_entities_to_player
  - broadcast_entity_spawn
  - broadcast_entity_remove
  - _entity_within_tracking_range
  - ENTITY_TYPE_IDS
"""

import logging

from protocol.data_types import (
    write_varint, write_double, write_short,
    write_uuid, write_angle, write_boolean, write_ubyte,
)
from network.connection import Connection

logger = logging.getLogger("PyMC.实体")

# --- 实体类型 ID 映射 (1.21.1 注册表) ---
# 来源: PrismarineJS/minecraft-data pc/1.20.5 entities.json
# (dataPaths 将 1.21/1.21.1 映射到该注册表)
ENTITY_TYPE_IDS = {
    "item": 58,
    "cow": 22,
    "pig": 77,
    "sheep": 87,
    "zombie": 124,
    "lightning_bolt": 64,
}


def _encode_entity_velocity_component(value: float) -> int:
    scaled = int(max(-3.9, min(3.9, value)) * 8000.0)
    return max(-32768, min(32767, scaled))


def _entity_within_tracking_range(entity, conn: Connection, range_chunks: int = 10) -> bool:
    max_distance = (range_chunks * 16) ** 2
    return entity.distance_squared_to(conn.x, conn.y, conn.z) <= max_distance


async def _send_experience_orb_spawn(conn: Connection, entity):
    payload = bytearray()
    payload.extend(write_varint(entity.entity_id))
    payload.extend(write_double(entity.x))
    payload.extend(write_double(entity.y))
    payload.extend(write_double(entity.z))
    payload.extend(write_short(int(entity.metadata.get("count", 1))))
    await conn.send_packet(0x02, bytes(payload))


async def _send_generic_entity_spawn(conn: Connection, entity):
    type_name = entity.metadata.get("mob_type", entity.kind)
    entity_type_id = ENTITY_TYPE_IDS.get(type_name)
    if entity_type_id is None:
        from protocol.gamedata import entity_type_ids
        entity_type_id = entity_type_ids().get(f"minecraft:{str(type_name).split(':')[-1]}")
    if entity_type_id is None:
        return

    payload = bytearray()
    payload.extend(write_varint(entity.entity_id))
    payload.extend(write_uuid(entity.uuid_value))
    payload.extend(write_varint(entity_type_id))
    payload.extend(write_double(entity.x))
    payload.extend(write_double(entity.y))
    payload.extend(write_double(entity.z))
    payload.extend(write_angle(entity.pitch))
    payload.extend(write_angle(entity.yaw))
    payload.extend(write_angle(entity.yaw))
    payload.extend(write_varint(getattr(entity, "spawn_data", 0)))
    payload.extend(write_short(_encode_entity_velocity_component(entity.vx)))
    payload.extend(write_short(_encode_entity_velocity_component(entity.vy)))
    payload.extend(write_short(_encode_entity_velocity_component(entity.vz)))
    await conn.send_packet(0x01, bytes(payload))

    if entity.kind == "mob" and conn.protocol_version == 767 and hasattr(entity, "attributes"):
        await _send_mob_state(conn, entity)
        if any(entity.equipment):
            from world.mob_equipment import send
            await send(conn, entity)

    if entity.kind == "arrow" and conn.protocol_version == 767:
        from protocol.packet_map import get_clientbound_packet
        from world.arrows import build_data
        await conn.send_packet(get_clientbound_packet(767, "entity_metadata"), build_data(entity))

    if getattr(entity, "passenger", None) is not None:
        from protocol.packet_map import get_clientbound_packet
        pid = get_clientbound_packet(conn.protocol_version, "set_passengers")
        if pid is not None:
            await conn.send_packet(pid, build_passengers_payload(entity))

    if entity.kind == "tnt":
        # PrimedTnt data: 8 = fuse (VarInt), 9 = block state (TNT)
        from protocol.packet_map import get_clientbound_packet
        from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
        meta = bytearray()
        meta.extend(write_varint(entity.entity_id))
        meta.extend(write_ubyte(8))
        meta.extend(write_varint(1))
        meta.extend(write_varint(int(entity.metadata.get("fuse", 80))))
        meta.extend(write_ubyte(9))
        meta.extend(write_varint(14))
        meta.extend(write_varint(BLOCK_NAME_TO_DEFAULT_STATE.get("minecraft:tnt", 0)))
        meta.extend(write_ubyte(0xFF))
        pid = get_clientbound_packet(conn.protocol_version, "entity_metadata") or 0x58
        await conn.send_packet(pid, bytes(meta))

    # 生物不带自定义名称 (与原版一致): 客户端按实体类型显示本地化名称。
    # 物品实体需要 metadata index 8 (Slot) 才能渲染出具体物品。
    if entity.kind == "item":
        from world.inventory import ItemStack, encode_slot_entry
        from protocol.packet_map import get_clientbound_packet
        if hasattr(entity, "item_stack"):
            stack = entity.item_stack()
        else:
            stack = ItemStack(entity.metadata.get("item_name", "minecraft:stone"),
                              max(1, int(entity.metadata.get("count", 1))))
        meta = bytearray()
        meta.extend(write_varint(entity.entity_id))
        meta.extend(write_ubyte(8))   # index 8: item stack
        meta.extend(write_varint(7))  # type 7 = Slot
        meta.extend(encode_slot_entry(stack))
        meta.extend(write_ubyte(0xFF))
        pid = get_clientbound_packet(conn.protocol_version, "entity_metadata") or 0x58
        await conn.send_packet(pid, bytes(meta))


def build_mob_data(mob) -> bytes:
    """Set Entity Data: Entity 0 and 2-5, LivingEntity 8 (draws a bow), 9 (health, 1.0 for the client until it is
    told) and 12 (arrows in it), Mob 15 (left-handed, aggressive: raised arms), AgeableMob and Zombie 16 (baby), Slime 16, EnderMan 17-18, Sheep 17."""
    from protocol.data_types import write_float
    from protocol.text import component_to_nbt
    from world.cat import CROUCHES, SPRINTS
    from world.entity_nbt import _DYES, name_component
    from world.monsters import ZOMBIES
    gait = mob.cat.gait if mob.cat is not None else 0
    name = name_component(mob)
    out = bytearray(write_varint(mob.entity_id))
    out += write_ubyte(0) + write_varint(0) + write_ubyte(
        (0x40 if mob.glowing else 0) | (1 if mob.fire_ticks > 0 else 0) | (8 if gait == SPRINTS else 0))
    if gait == CROUCHES:
        out += write_ubyte(6) + write_varint(21) + write_varint(5)
    elif mob.cat is not None:
        out += write_ubyte(6) + write_varint(21) + write_varint(0)
    out += write_ubyte(2) + write_varint(6) + write_boolean(name is not None)
    if name is not None:
        out += component_to_nbt(name)
    for index, value in ((3, mob.custom_name_visible), (4, mob.silent), (5, mob.no_gravity)):
        out += write_ubyte(index) + write_varint(8) + write_boolean(value)
    out += write_ubyte(8) + write_varint(0) + write_ubyte(0 if mob.draw_ticks is None else 1)
    out += write_ubyte(9) + write_varint(3) + write_float(mob.health)
    out += write_ubyte(12) + write_varint(1) + write_varint(mob.arrow_count)
    out += write_ubyte(15) + write_varint(0) + write_ubyte(_mob_flags(mob))
    if mob.animal is not None or mob.mob_type in ZOMBIES:
        out += write_ubyte(16) + write_varint(8) + write_boolean(mob.baby)
    if mob.mob_type == "slime":
        out += write_ubyte(16) + write_varint(1) + write_varint(mob.size)
    if mob.mob_type == "enderman":                  # 16 is the block it carries
        out += write_ubyte(17) + write_varint(8) + write_boolean(mob.creepy)
        out += write_ubyte(18) + write_varint(8) + write_boolean(mob.stared)
    if mob.mob_type == "sheep":
        out += write_ubyte(17) + write_varint(0) + write_ubyte(_DYES.index(mob.color) | (0x10 if mob.sheared else 0))
    for index, kind, value in mob.own_data():
        out += write_ubyte(index) + _own_value(kind, value)
    return bytes(out + write_ubyte(0xFF))


def _own_value(kind: str, value) -> bytes:
    """An entity data value with the id of its serializer (EntityDataSerializers)"""
    from protocol.gamedata import registry_index
    from world.entity_nbt import _DYES
    if kind == "byte":
        return write_varint(0) + write_ubyte(value)
    if kind == "int":
        return write_varint(1) + write_varint(value)
    if kind == "dye":
        return write_varint(1) + write_varint(_DYES.index(value))
    if kind == "string":
        from protocol.data_types import write_string
        return write_varint(4) + write_string(value)
    if kind == "pose":
        return write_varint(21) + write_varint(value)
    if kind == "bool":
        return write_varint(8) + write_boolean(value)
    if kind == "uuid":                              # optional
        return write_varint(13) + write_boolean(value is not None) + (b"" if value is None else write_uuid(value))
    if kind == "cat_variant":                       # a built-in registry: the plain id
        return write_varint(22) + write_varint(value)
    assert kind == "wolf_variant"                   # a registry holder: 0 would be an inline definition
    return write_varint(23) + write_varint(registry_index("minecraft:wolf_variant")["minecraft:" + value] + 1)


def _mob_flags(mob) -> int:
    """Mob.DATA_MOB_FLAGS_ID"""
    from world.monsters import ZOMBIES
    from world.snbt import number
    aggressive = mob.aiming or (mob.mob_type in ZOMBIES and mob.aggressive_ticks >= 5)
    return ((0 if mob.ai_enabled else 1) | (2 if number(mob.kept_nbt.get("LeftHanded")) else 0)
            | (4 if aggressive else 0))


async def _send_mob_state(conn: Connection, mob):
    """What ServerEntity.sendPairingData adds to the spawn packet: the entity data and the changed attributes."""
    from protocol.packet_map import get_clientbound_packet
    await conn.send_packet(get_clientbound_packet(767, "entity_metadata"), build_mob_data(mob))
    attributes = mob.attributes.packet(mob.entity_id)
    if attributes is not None:
        await conn.send_packet(get_clientbound_packet(767, "entity_update_attributes"), attributes)


async def sync_mob_state(server):
    """ServerEntity.sendDirtyEntityData: tell the watchers when a mob's health, name or attributes changed."""
    players = None
    for mob in server.entity_manager.of_kind("mob"):
        state = (mob.health, mob.custom_name, mob.custom_name_visible, mob.silent, mob.no_gravity, mob.glowing,
                 mob.sheared, mob.color, mob.baby, mob.fire_ticks > 0, mob.size, mob.creepy, mob.stared, mob.attributes_version,
                 mob.draw_ticks is not None, mob.arrow_count, _mob_flags(mob), mob.cat is not None and mob.cat.gait,
                 # the clients only need to know whether a wolf is angry
                 tuple(value > 0 if index == 21 else value for index, _, value in mob.own_data()))
        if state == getattr(mob, "_sent_state", None):
            continue
        mob._sent_state = state
        if players is None:
            players = [p for p in server.get_online_players() if p.protocol_version == 767]
        for conn in players:
            if mob.entity_id in conn.tracked_entities:
                await _send_mob_state(conn, mob)


def build_entity_teleport_payload(entity) -> bytes:
    """构建 Entity Teleport 数据包负载。"""
    payload = bytearray()
    payload.extend(write_varint(entity.entity_id))
    payload.extend(write_double(entity.x))
    payload.extend(write_double(entity.y))
    payload.extend(write_double(entity.z))
    payload.extend(write_angle(entity.yaw))
    payload.extend(write_angle(entity.pitch))
    payload.extend(write_boolean(entity.on_ground))
    return bytes(payload)


async def _send_entity_teleport(conn: Connection, entity):
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "entity_teleport")
    if pid is not None:
        await conn.send_packet(pid, build_entity_teleport_payload(entity))


def build_remove_entities(entity_ids: list[int]) -> bytes:
    """构建 Remove Entities 数据包负载 (0x42)。"""
    payload = bytearray()
    payload.extend(write_varint(len(entity_ids)))
    for eid in entity_ids:
        payload.extend(write_varint(eid))
    return bytes(payload)


async def broadcast_teleport(server, entity):
    """Tell the watchers at once where an entity is, not with the next regular update."""
    for conn in server.get_online_players():
        if entity.entity_id in conn.tracked_entities:
            await _send_entity_teleport(conn, entity)


async def sync_quick_mobs(server, tick_count: int):
    """A jump is about as long as the pause between two regular updates: send slimes, rabbits, goats and parrots in the air every
    3 ticks, and running wolves, ramming goats, rolling pandas and horses with a rider."""
    if tick_count % 3 == 0:
        for mob in server.entity_manager.of_kind("mob"):
            if (mob.airborne or (mob.flight is not None and not mob.on_ground) or mob.passenger is not None or (mob.panda is not None and mob.panda.rolling) or (mob.mob_type == "rabbit" and mob.hop_wait > 7)
                    or (mob.goat is not None and mob.goat.ram is not None and mob.goat.ram.edge is not None)
                    or (mob.mob_type == "wolf" and (abs(mob.vx) > 0.05 or abs(mob.vz) > 0.05))):
                await broadcast_teleport(server, mob)


async def _send_entity_remove(conn: Connection, entity_ids: list[int]):
    from protocol.packet_map import get_clientbound_packet
    if not entity_ids:
        return
    payload = build_remove_entities(entity_ids)
    pid = get_clientbound_packet(conn.protocol_version, "remove_entities")
    if pid is not None:
        await conn.send_packet(pid, payload)


async def _send_visible_entities_to_player(conn: Connection, server):
    for entity in server.entity_manager.list_entities():
        if entity.entity_id in conn.tracked_entities:
            continue
        if not _entity_within_tracking_range(entity, conn, server.view_distance):
            continue
        if entity.kind == "orb":
            await _send_experience_orb_spawn(conn, entity)
            conn.tracked_entities.add(entity.entity_id)
        elif entity.kind in {"item", "mob", "tnt", "minecart", "arrow", "llama_spit"}:
            await _send_generic_entity_spawn(conn, entity)
            conn.tracked_entities.add(entity.entity_id)


async def broadcast_entity_spawn(server, entity):
    for conn in server.get_online_players():
        if entity.entity_id in conn.tracked_entities:
            continue
        if not _entity_within_tracking_range(entity, conn, server.view_distance):
            continue
        if entity.kind == "orb":
            await _send_experience_orb_spawn(conn, entity)
            conn.tracked_entities.add(entity.entity_id)
        elif entity.kind in {"item", "mob", "lightning_bolt", "tnt", "minecart", "arrow", "llama_spit"}:
            await _send_generic_entity_spawn(conn, entity)
            conn.tracked_entities.add(entity.entity_id)


async def broadcast_entity_remove(server, entity_ids: list[int]):
    for conn in server.get_online_players():
        conn.tracked_entities.difference_update(entity_ids)
        await _send_entity_remove(conn, entity_ids)


def build_passengers_payload(vehicle) -> bytes:
    passenger = getattr(vehicle, "passenger", None)
    ids = [passenger.entity_id] if passenger is not None else []
    return write_varint(vehicle.entity_id) + write_varint(len(ids)) + b"".join(write_varint(i) for i in ids)


async def broadcast_passengers(server, vehicle):
    """Set Passengers to everyone who sees the vehicle."""
    from protocol.packet_map import get_clientbound_packet
    payload = build_passengers_payload(vehicle)
    for conn in server.get_online_players():
        if vehicle.entity_id not in conn.tracked_entities and getattr(vehicle, "passenger", None) is not conn:
            continue
        pid = get_clientbound_packet(conn.protocol_version, "set_passengers")
        if pid is not None:
            await conn.send_packet(pid, payload)


async def sync_minecarts(server):
    """Minecarts move every tick: teleport them for their watchers (the rest syncs every 10 ticks)."""
    from protocol.packet_map import get_clientbound_packet
    from world.minecart import minecarts
    carts = [c for c in minecarts(server)
             if c.passenger is not None or abs(c.x - c.prev_x) + abs(c.z - c.prev_z) > 1e-4]
    if not carts:
        return
    for conn in server.get_online_players():
        pid = get_clientbound_packet(conn.protocol_version, "entity_teleport")
        if pid is None:
            continue
        for cart in carts:
            if cart.entity_id in conn.tracked_entities:
                await conn.send_packet(pid, build_entity_teleport_payload(cart))
