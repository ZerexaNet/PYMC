"""
Block entity data for blocks that are not menus (block audit 1e-2): signs, hanging signs,
chiseled bookshelves, decorated pots and jukeboxes.

The data lives in the block container store (ContainerData in world/block_behavior.py, saved
to containers.json): the items in ContainerData.items, everything else (sign text) in
ContainerData.extra. Clients get it with Block Entity Data packets: right after each chunk
(handlers/play/chunks.py) and whenever it changes, as vanilla's BlockEntity.getUpdatePacket.
"""

from __future__ import annotations

import json

# BuiltInRegistries.BLOCK_ENTITY_TYPE protocol ids in 1.21.1 (vanilla data generator,
# reports/registries.json "minecraft:block_entity_type")
BLOCK_ENTITY_TYPE_IDS = {
    "furnace": 0, "chest": 1, "trapped_chest": 2, "ender_chest": 3, "jukebox": 4, "dispenser": 5, "dropper": 6,
    "sign": 7, "hanging_sign": 8, "mob_spawner": 9, "piston": 10, "brewing_stand": 11, "enchanting_table": 12,
    "end_portal": 13, "beacon": 14, "skull": 15, "daylight_detector": 16, "hopper": 17, "comparator": 18,
    "banner": 19, "structure_block": 20, "end_gateway": 21, "command_block": 22, "shulker_box": 23, "bed": 24,
    "conduit": 25, "barrel": 26, "smoker": 27, "blast_furnace": 28, "lectern": 29, "bell": 30, "jigsaw": 31,
    "campfire": 32, "beehive": 33, "sculk_sensor": 34, "calibrated_sculk_sensor": 35, "sculk_catalyst": 36,
    "sculk_shrieker": 37, "chiseled_bookshelf": 38, "brushable_block": 39, "decorated_pot": 40, "crafter": 41,
    "trial_spawner": 42, "vault": 43,
}

# block entity types whose update tag clients use (SignBlockEntity, DecoratedPotBlockEntity,
# CampfireBlockEntity)
_SYNCED = ("sign", "hanging_sign", "decorated_pot", "campfire")


def block_entity_type(block_name: str) -> str | None:
    """The block entity type kept here for a block, or None."""
    short = block_name.split(":")[-1]
    if short.endswith("_hanging_sign"):
        return "hanging_sign"
    if short.endswith("_sign"):
        return "sign"
    if short in ("chiseled_bookshelf", "decorated_pot", "jukebox", "beacon", "lectern"):
        return short
    if short in ("campfire", "soul_campfire"):
        return "campfire"
    return None


def ensure(x: int, y: int, z: int, block_name: str):
    """The block entity at a position, created when missing (BaseEntityBlock.newBlockEntity)."""
    kind = block_entity_type(block_name)
    return None if kind is None else ensure_kind(x, y, z, kind)


def ensure_kind(x: int, y: int, z: int, kind: str):
    """The block entity of a type at a position, created when missing."""
    from .block_behavior import container_manager
    container = container_manager.get_container(x, y, z)
    if container is None or container.type != kind:
        container_manager.remove_container(x, y, z)
        container = container_manager.create_container(x, y, z, kind)
        _index_add((x, y, z), kind)
    return container


# ---------------------------------------------------------------- signs

DEFAULT_SIDE = {"messages": ["", "", "", ""], "color": "black", "glowing": False}


def sign_side(container, front: bool) -> dict:
    """SignText of one side (messages are plain text lines)."""
    key = "front" if front else "back"
    side = container.extra.get(key)
    if not isinstance(side, dict):
        side = container.extra[key] = json.loads(json.dumps(DEFAULT_SIDE))
    return side


def sign_has_message(container, front: bool) -> bool:
    """SignText.hasMessage."""
    return any(line for line in sign_side(container, front)["messages"])


def _sign_text_nbt(side: dict) -> dict:
    from protocol.nbt import NbtByte
    # SignText.DIRECT_CODEC: messages use ComponentSerialization.FLAT_CODEC (a JSON string each);
    # a literal without style is a JSON string primitive
    return {"messages": [json.dumps(str(line), ensure_ascii=False) for line in side["messages"]],
            "color": side.get("color", "black"),
            "has_glowing_text": NbtByte(1 if side.get("glowing") else 0)}


def _item_nbt(stack) -> dict:
    return {"id": stack.item_id, "count": int(stack.count)}


def client_nbt(container) -> dict | None:
    """BlockEntity.getUpdateTag (saveCustomOnly) for the types clients render."""
    from protocol.nbt import NbtByte
    if container.type in ("sign", "hanging_sign"):
        return {"front_text": _sign_text_nbt(sign_side(container, True)),
                "back_text": _sign_text_nbt(sign_side(container, False)),
                "is_waxed": NbtByte(1 if container.extra.get("waxed") else 0)}
    if container.type == "campfire":
        # ContainerHelper.saveAllItems(tag, items, true): the list is always there
        return {"Items": [dict(_item_nbt(stack), Slot=NbtByte(slot)) for slot, stack in enumerate(container.items)
                          if stack is not None and not stack.is_empty]}
    if container.type == "decorated_pot":
        tag = {}
        stack = container.items[0] if container.items else None
        if stack is not None and not stack.is_empty:
            tag["item"] = _item_nbt(stack)
        return tag
    return None


def block_entity_data_payload(pos, container) -> bytes | None:
    """Block Entity Data (0x07 in 1.21.1): position, block entity type, anonymous NBT."""
    from protocol.data_types import write_position, write_varint
    from protocol.nbt import encode_nbt
    tag = client_nbt(container)
    if tag is None:
        return None
    return (write_position(*pos) + write_varint(BLOCK_ENTITY_TYPE_IDS[container.type])
            + encode_nbt(tag, with_type=True))


async def send_block_entity(conn, pos, container=None) -> None:
    from protocol.packet_map import get_clientbound_packet
    from .block_behavior import container_manager
    if getattr(conn, "protocol_version", 767) != 767:
        return
    container = container or container_manager.get_container(*pos)
    payload = block_entity_data_payload(pos, container) if container is not None else None
    pid = get_clientbound_packet(767, "tile_entity_data")
    if payload is not None and pid is not None:
        await conn.send_packet(pid, payload)


async def broadcast_block_entity(server, pos) -> None:
    """Level.sendBlockUpdated for a block entity: every player that has the chunk."""
    x, _, z = pos
    for player in server.get_online_players():
        if (x >> 4, z >> 4) in getattr(player, "loaded_chunks", ()):
            await send_block_entity(player, pos)


# chunk -> positions of synced block entities; built from the store on first use, kept by ensure()
_INDEX: dict[tuple[int, int], set] | None = None


def _index_add(pos, kind) -> None:
    if _INDEX is not None and kind in _SYNCED:
        _INDEX.setdefault((pos[0] >> 4, pos[2] >> 4), set()).add(pos)


def reset_index() -> None:
    """Forget the chunk index (after the container store was loaded or replaced)."""
    global _INDEX
    _INDEX = None


async def send_chunk_block_entities(conn, cx: int, cz: int) -> None:
    """The block entities of a chunk that was just sent (ClientboundLevelChunkWithLightPacket's list)."""
    global _INDEX
    from .block_behavior import container_manager
    if _INDEX is None:
        _INDEX = {}
        for pos, container in list(container_manager.containers.items()):
            _index_add(pos, container.type)
    positions = _INDEX.get((cx, cz))
    if not positions:
        return
    for pos in list(positions):
        container = container_manager.get_container(*pos)
        if container is None or container.type not in _SYNCED:
            positions.discard(pos)
            continue
        await send_block_entity(conn, pos, container)
