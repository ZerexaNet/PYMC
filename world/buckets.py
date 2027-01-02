"""Water, lava and empty buckets used on the world (vanilla 1.21.1 BucketItem).

The client sends Use Item On for the block it looks at and, when that does nothing, Use Item with the next
sequence number. BucketItem works in the second step and casts its own ray. PyMC has no outline shapes, so the
block that ray would hit is the one of the Use Item On; only the fluids in front of it are looked up here.

Not here: buckets of fish, axolotls and tadpoles, placing powder snow, water in the Nether.
"""

from __future__ import annotations

import math

from .fluids import LAVA, WATER, legacy_block, tables
from .simple_interactions import _event, _item, _name_props, _set, _state, _sync, _with

BUCKET = "minecraft:bucket"
FLUID_OF = {"minecraft:water_bucket": WATER, "minecraft:lava_bucket": LAVA}
OFFHAND_SLOT = 40
_FACES = ((0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1), (-1, 0, 0), (1, 0, 0))


def is_bucket(stack) -> bool:
    return stack is not None and not stack.is_empty and (stack.item_id == BUCKET or stack.item_id in FLUID_OF)


def held_slot(conn, hand: int) -> int:
    return OFFHAND_SLOT if hand == 1 else conn.selected_hotbar_slot


async def use_bucket(conn, server, hand: int, hit=None) -> bool:
    """BucketItem.use. ``hit`` is (block position, face, hit point) of the block the player looks at, or None."""
    if conn.gamemode == "spectator":
        return False
    stack = conn.inventory_obj.get_slot(held_slot(conn, hand))
    if stack.item_id == BUCKET:
        pos = _source_in_view(conn, server, hit) or (hit[0] if hit is not None else None)
        return pos is not None and _may_interact(conn, server, pos) and await _pick_up(conn, server, hand, pos)
    if hit is None:
        return False
    pos, face, _ = hit
    beside = _beside(pos, face)
    if not _may_interact(conn, server, pos) or conn.gamemode == "adventure":
        return False
    fluid = FLUID_OF[stack.item_id]
    target = pos if fluid == WATER and tables().container[_state(server, *pos) or 0] else beside
    if not (await _empty(conn, server, target, fluid)
            or (target != beside and await _empty(conn, server, beside, fluid))):
        return False
    if conn.gamemode != "creative":             # getEmptySuccessItem
        await _exchange(conn, server, hand, _item("bucket"))
    return True


def _beside(pos, face: int):
    dx, dy, dz = _FACES[face]
    return pos[0] + dx, pos[1] + dy, pos[2] + dz


def _may_interact(conn, server, pos) -> bool:
    from handlers.play.blocks import _is_spawn_protected
    return not _is_spawn_protected(conn, server, pos[0], pos[2]) and conn.gamemode != "adventure"


async def _pick_up(conn, server, hand: int, pos) -> bool:
    """BucketPickup.pickupBlock"""
    state = _state(server, *pos)
    if state is None:
        return False
    name, props = _name_props(state)
    if name == "minecraft:bubble_column" or (name == "minecraft:water" and props["level"] == "0"):
        new, result, sound = 0, "water_bucket", "item.bucket.fill"
    elif name == "minecraft:lava" and props["level"] == "0":
        new, result, sound = 0, "lava_bucket", "item.bucket.fill_lava"
    elif name == "minecraft:powder_snow":
        new, result, sound = 0, "powder_snow_bucket", "item.bucket.fill_powder_snow"
    elif props.get("waterlogged") == "true" and (name != "minecraft:barrier" or conn.gamemode == "creative"):
        new, result, sound = _with(state, waterlogged="false"), "water_bucket", "item.bucket.fill"
    else:
        return False
    await _set(server, *pos, new)
    if name == "minecraft:powder_snow":
        from handlers.play.blocks import _broadcast_world_event
        await _broadcast_world_event(server, 2001, *pos, state)
    await _bucket_sound(server, conn, pos, sound)
    _event(server, "fluid_pickup", pos, conn)
    await _exchange(conn, server, hand, _item(result))
    return True


async def _empty(conn, server, pos, fluid: int) -> bool:
    """BucketItem.emptyContents at one position."""
    from handlers.play.blocks import _is_replaceable
    state = _state(server, *pos)
    if state is None or not -64 <= pos[1] <= 319:
        return False
    t = tables()
    name, _ = _name_props(state)
    replaceable = state in t.air or _is_replaceable(state) or not t.solid[state]
    # LiquidBlockContainer.canPlaceLiquid: a waterlogged block takes a bucket too, and stays as it is
    takes_water = fluid == WATER and (state in t.waterlogged or _name_props(state)[1].get("waterlogged") == "true")
    if name == "minecraft:barrier" and conn.gamemode != "creative":
        takes_water = False
    if not replaceable and not takes_water:
        return False
    if fluid == WATER and t.container[state]:
        wet = t.waterlogged.get(state)
        if wet is not None:
            await _douse(server, pos, state)
            await _set(server, *pos, wet)
            if getattr(server, "fluid_system", None) is not None:
                server.fluid_system.schedule(tuple(pos), WATER)
    else:
        if state not in t.air and not t.liquid[state]:                      # Level.destroyBlock(pos, true)
            await server._redstone_effect("drop", {"pos": tuple(pos), "state": state})
        new = legacy_block(fluid, 8, False)
        if new != state:
            await _set(server, *pos, new)
    await _bucket_sound(server, conn, pos, "item.bucket.empty_lava" if fluid == LAVA else "item.bucket.empty")
    _event(server, "fluid_place", pos, conn)
    return True


async def _douse(server, pos, state: int) -> None:
    """CampfireBlock and AbstractCandleBlock.placeLiquid: a lit one goes out."""
    name, props = _name_props(state)
    if props.get("lit") == "true" and hasattr(server, "play_sound"):
        sound = "entity.generic.extinguish_fire" if name.endswith("campfire") else "block.candle.extinguish"
        await server.play_sound(pos, "minecraft:" + sound, 1.0, 1.0, 4)


async def _bucket_sound(server, conn, pos, sound: str) -> None:
    """The player's own client plays the sound itself."""
    if hasattr(server, "play_sound"):
        await server.play_sound(pos, "minecraft:" + sound, 1.0, 1.0, 4, exclude=conn)


async def _exchange(conn, server, hand: int, result, once: bool = True) -> None:
    """ItemUtils.createFilledResult for the hand that holds the bucket. ``once``: not again in creative."""
    inv, slot = conn.inventory_obj, held_slot(conn, hand)
    if conn.gamemode == "creative":
        if once and any(s is not None and not s.is_empty and s.item_id == result.item_id for s in inv.slots[:36]):
            return
        inv.add_item(result)
    else:
        held = inv.get_slot(slot)
        if held.count == 1:
            inv.set_slot(slot, result)
        else:
            held.count -= 1
            if inv.add_item(result) > 0:                                    # Player.drop
                entity = server.entity_manager.create_item(conn.x, conn.y + 1.3, conn.z, item_name=result.item_id,
                                                           count=1, stack=result)
                from handlers.play.entities import broadcast_entity_spawn
                await broadcast_entity_spawn(server, entity)
    await _sync(conn)


def _source_in_view(conn, server, hit):
    """The first block with a source fluid on the line of sight, before ``hit`` (ClipContext.Fluid.SOURCE_ONLY)."""
    t = tables()
    eye = (conn.x, conn.y + (1.27 if getattr(conn, "sneaking", False) else 1.62), conn.z)
    yaw, pitch = math.radians(getattr(conn, "yaw", 0.0)), math.radians(getattr(conn, "pitch", 0.0))
    look = (-math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch))
    reach = 5.0 if conn.gamemode == "creative" else 4.5
    if hit is not None:
        reach = min(reach, math.dist(eye, hit[2]) + 1.0e-4)
    for pos, enter, leave in _cells(eye, look, reach):
        state = _state(server, *pos) or 0
        fluid = t.type[state]
        if fluid not in (WATER, LAVA):
            continue
        above = t.type[_state(server, pos[0], pos[1] + 1, pos[2]) or 0]
        if above and (above >= LAVA) == (fluid >= LAVA):
            return pos
        # the surface is at 8/9 of the block
        top = pos[1] + 8.0 / 9.0
        low = min(eye[1] + look[1] * enter, eye[1] + look[1] * min(leave, reach))
        if low <= top:
            return pos
    return None


def _cells(eye, look, reach: float):
    """The blocks a ray goes through: (position, distance in, distance out)."""
    cell = [math.floor(v) for v in eye]
    step = [1 if d > 0 else -1 for d in look]
    delta = [abs(1.0 / d) if d else math.inf for d in look]
    border = [((cell[i] + (step[i] > 0)) - eye[i]) / look[i] if look[i] else math.inf for i in range(3)]
    enter = 0.0
    while enter <= reach:
        axis = border.index(min(border))
        yield tuple(cell), enter, border[axis]
        enter = border[axis]
        cell[axis] += step[axis]
        border[axis] += delta[axis]
