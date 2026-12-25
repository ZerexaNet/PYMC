"""
药水效果与玩家的衔接：喝药水、喷溅/滞留药水、牛奶清除、每 tick 结算、
Entity Effect / Remove Entity Effect 发包。

效果本体在 world/effects.py。玩家身上的容器挂在 conn.effects
（EffectContainer），conn.max_health / conn.absorption 在此初始化。
"""

from __future__ import annotations

import logging

logger = logging.getLogger("PyMC.药水")


def container_of(conn):
    from world.effects import EffectContainer
    container = getattr(conn, "effects", None)
    if container is None:
        container = conn.effects = EffectContainer()
    if not hasattr(conn, "max_health"):
        conn.max_health = 20.0
    if not hasattr(conn, "absorption"):
        conn.absorption = 0.0
    return container


async def _send_effect_packet(conn, instance, remove=False):
    from protocol.data_types import write_byte, write_varint
    from protocol.packet_map import get_clientbound_packet
    name = "remove_entity_effect" if remove else "entity_effect"
    pid = get_clientbound_packet(conn.protocol_version, name)
    if pid is None:
        return
    from world.effects import effect_id
    eid = effect_id(instance.effect if not isinstance(instance, str) else instance)
    if eid is None:
        return
    payload = bytearray(write_varint(conn.entity_id))
    payload.extend(write_varint(eid))
    if not remove:
        payload.extend(write_byte(instance.amplifier))
        payload.extend(write_varint(instance.duration))
        flags = (0x01 if instance.ambient else 0) | (0x02 if instance.show_particles else 0) \
            | (0x04 if instance.show_icon else 0)
        payload.extend(write_byte(flags))
    await conn.send_packet(pid, bytes(payload))


async def apply_effects(conn, instances) -> None:
    container = container_of(conn)
    for instance in instances:
        container.add(instance, target=conn)
        if instance.effect not in ("instant_health", "instant_damage", "saturation"):
            await _send_effect_packet(conn, container.get(instance.effect) or instance)
    from handlers.play.join import _send_update_health
    await _send_update_health(conn)
    from world.advancement_triggers import fire
    fire(conn, "effects_changed", effects=container)


async def clear_effects(conn) -> None:
    container = container_of(conn)
    for effect in container.clear():
        await _send_effect_packet(conn, effect, remove=True)
    conn.absorption = 0.0


async def tick_effects(conn, server) -> None:
    """每游戏刻结算玩家效果（在玩家 tick 中调用）。"""
    container = getattr(conn, "effects", None)
    if container is None or len(container) == 0:
        return
    health_before = conn.health
    for effect in container.tick(conn):
        await _send_effect_packet(conn, effect, remove=True)
        if effect == "absorption":
            conn.absorption = 0.0
    if conn.health != health_before:
        from handlers.play.join import _send_update_health
        await _send_update_health(conn)
        if conn.health <= 0 and not getattr(conn, "_dead", False):
            from handlers.play.join import _kill_player
            await _kill_player(conn, server, f"{conn.username} 死于药水效果")


async def handle_use_item(conn, payload, server) -> bool:
    """
    Use Item（空中右键）：喝药水 / 喝牛奶 / 扔喷溅与滞留药水。
    返回是否处理了该物品（未处理时保持原 TODO 行为）。
    注：原版喝药水需要 1.6 秒蓄力，这里简化为立即生效。
    """
    from handlers.play.blocks import _acknowledge_block_change
    from protocol.data_types import read_float, read_varint
    hand, sequence, offset = 0, None, 0
    if payload:
        hand, offset = read_varint(payload, offset)
        if conn.protocol_version >= 759:
            sequence, offset = read_varint(payload, offset)
        if conn.protocol_version == 767:
            conn.yaw, offset = read_float(payload, offset)
            conn.pitch, offset = read_float(payload, offset)
    try:
        return await _use_item(conn, server, hand, sequence)
    finally:
        if sequence is not None:
            # until then the client shows the blocks it predicted, such as poured water
            await _acknowledge_block_change(conn, sequence)


async def _use_item(conn, server, hand: int, sequence: int | None) -> bool:
    inv = getattr(conn, "inventory_obj", None)
    if inv is None:
        return False
    from world.buckets import held_slot, is_bucket, use_bucket
    held = inv.get_slot(held_slot(conn, hand))
    if held is None or held.is_empty:
        return False
    if is_bucket(held):
        from handlers.play.blocks import _within_reach
        clicked = getattr(conn, "last_use_on", None)
        hit = None
        if clicked is not None and sequence == clicked[0] + 1 and hand == clicked[1] and _within_reach(conn, *clicked[2]):
            hit = clicked[2:]
        return await use_bucket(conn, server, hand, hit)
    if hand != 0:
        return False
    item_id = held.item_id

    if item_id in ("minecraft:lily_pad", "minecraft:frogspawn"):
        # PlaceOnWaterBlockItem: ray to a water source, place on the block above it
        hit = water_source_hit(conn, server)
        if hit is None:
            return False
        from handlers.play.blocks import _use_item_on
        x, y, z = hit
        await _use_item_on(conn, server, 0, x, y + 1, z, 1, (0.5, 0.0, 0.5), place_at_target=True)
        return True

    from world.advancement_triggers import fire
    from world.vibrations import post
    if item_id == "minecraft:milk_bucket":
        fire(conn, "consume_item", server, item=held)
        await clear_effects(conn)
        _replace_held(conn, inv, held, "minecraft:bucket")
        post(server, "item_interact_finish", (conn.x, conn.y, conn.z), conn)
        await _sync_slot(conn)
        return True

    if item_id not in ("minecraft:potion", "minecraft:splash_potion",
                       "minecraft:lingering_potion"):
        return False

    from world.effects import potion_effects
    potion_name = str((held.nbt or {}).get("potion", "water"))
    if item_id == "minecraft:potion":
        fire(conn, "consume_item", server, item=held)
        await apply_effects(conn, potion_effects(potion_name))
        _replace_held(conn, inv, held, "minecraft:glass_bottle")
        post(server, "drink", (conn.x, conn.y, conn.z), conn)       # PotionItem.finishUsingItem
        post(server, "item_interact_finish", (conn.x, conn.y, conn.z), conn)
    elif item_id == "minecraft:splash_potion":
        # 喷溅：以投掷者位置为中心，4 格内玩家按距离缩放时长（原版近似）
        post(server, "projectile_shoot", (conn.x, conn.y + 1.52, conn.z), conn)
        await _splash(conn, server, potion_name, lingering=False)
        _consume_held(conn, inv, held)
    else:
        # 滞留：时长 1/4；药水云实体尚未实现，先按落点立即结算
        post(server, "projectile_shoot", (conn.x, conn.y + 1.52, conn.z), conn)
        await _splash(conn, server, potion_name, lingering=True)
        _consume_held(conn, inv, held)
    await _sync_slot(conn)
    return True


def water_source_hit(conn, server, reach: float | None = None):
    """
    The water source block the player looks at (ClipContext.Fluid.SOURCE_ONLY),
    or None when another block is in the way or nothing is in reach.
    """
    import math
    from handlers.play.blocks import _get_block_at
    from world.chunk_io import STATE_ID_TO_BLOCK
    from world.placement import _is_water_source
    if reach is None:
        reach = 5.0 if getattr(conn, "gamemode", "survival") == "creative" else 4.5
    yaw, pitch = math.radians(getattr(conn, "yaw", 0.0)), math.radians(getattr(conn, "pitch", 0.0))
    dx, dy, dz = -math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch)
    ex = conn.x
    ey = conn.y + (1.27 if getattr(conn, "sneaking", False) else 1.62)
    ez = conn.z
    last = None
    steps = int(reach / 0.05)
    for i in range(1, steps + 1):
        t = i * 0.05
        pos = (math.floor(ex + dx * t), math.floor(ey + dy * t), math.floor(ez + dz * t))
        if pos == last:
            continue
        last = pos
        state = _get_block_at(server, *pos)
        if not state:
            continue
        if _is_water_source(state):
            return pos
        name = STATE_ID_TO_BLOCK.get(state, ("", {}))[0]
        if name in ("minecraft:water", "minecraft:bubble_column"):
            continue          # flowing water: the ray goes through
        return None
    return None


async def _splash(conn, server, potion_name, lingering: bool):
    from world.effects import potion_effects
    for other in server.get_online_players():
        dx, dy, dz = other.x - conn.x, other.y - conn.y, other.z - conn.z
        dist = (dx * dx + dy * dy + dz * dz) ** 0.5
        if dist > 4.0:
            continue
        scale = 0.25 if lingering else max(0.0, 1.0 - dist / 4.0)
        await apply_effects(other, potion_effects(potion_name, scale=scale))
    # 生物：同样按距离施加（容器挂在 MobEntity.effects 上）
    manager = getattr(server, "entity_manager", None)
    if manager is not None:
        for entity in manager.list_entities():
            if getattr(entity, "kind", None) in (None, "item", "tnt"):
                continue
            if not hasattr(entity, "health"):
                continue
            dx, dy, dz = entity.x - conn.x, entity.y - conn.y, entity.z - conn.z
            dist = (dx * dx + dy * dy + dz * dz) ** 0.5
            if dist > 4.0:
                continue
            scale = 0.25 if lingering else max(0.0, 1.0 - dist / 4.0)
            container = container_of(entity)
            for instance in potion_effects(potion_name, scale=scale):
                container.add(instance, target=entity)


def _consume_held(conn, inv, held):
    if conn.gamemode in ("creative", "spectator"):
        return
    held.count -= 1
    if held.count <= 0:
        inv.set_slot(conn.selected_hotbar_slot, None)


def _replace_held(conn, inv, held, replacement_id):
    from world.inventory import ItemStack
    if conn.gamemode in ("creative", "spectator"):
        return
    held.count -= 1
    if held.count <= 0:
        inv.set_slot(conn.selected_hotbar_slot, ItemStack(replacement_id, 1))
    else:
        # 多个药水叠放时空瓶进背包（简化：直接加到背包空格，放不下则丢弃计数）
        for slot in range(36):
            if inv.get_held_item_from_slot(slot) is None:
                inv.set_slot(slot, ItemStack(replacement_id, 1))
                break


async def _sync_slot(conn):
    from world.inventory import send_slot_update
    conn.inventory_state_id = getattr(conn, "inventory_state_id", 0) + 1
    await send_slot_update(conn, conn.selected_hotbar_slot)
