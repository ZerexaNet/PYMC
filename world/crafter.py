"""
Crafter (block audit 1f-4), from the decompiled 1.21.1 CrafterBlock, CrafterBlockEntity,
CrafterMenu and CrafterSlot.

The nine grid slots live in the block container store (ContainerData type "crafter"); the
disabled slots are kept in ContainerData.extra["disabled_slots"] and the crafting countdown in
extra["crafting_ticks"]. Block state: orientation (front_top), triggered, crafting.

Redstone: both engines (world/rs/blocks.py Crafter, native/vanilla/behaviors.h Crafter) set
triggered and schedule a tick 4 later; the tick emits a "craft" effect, which the server loop
runs here (craft): the result and the recipe's remaining items go into the container in front,
else are shot out of the front; every filled slot loses one item.

Menu (minecraft:crafter_3x3, window type 7): slots 0-8 the grid, 9-44 the player's inventory,
45 the result (display only). Data slots 0-8: 1 = slot disabled, 9: triggered.
"""

from __future__ import annotations

import random

CRAFTER = "crafter"
MENU = "minecraft:crafter_3x3"
TITLE = "container.crafter"
GRID = 9
RESULT_SLOT = 45                          # after the player's 36 slots (CrafterMenu.addSlots)
CRAFTING_TICKS = 6
LEVEL_EVENT_CRAFT = 1049                  # LevelEvent.SOUND_CRAFTER_CRAFT
LEVEL_EVENT_FAIL = 1050                   # LevelEvent.SOUND_CRAFTER_FAIL
LEVEL_EVENT_SHOOT = 2010                  # LevelEvent.PARTICLES_CRAFTER_SHOOT (data: Direction 3D value)
_DIRECTIONS = ("down", "up", "north", "south", "west", "east")
_VEC = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1),
        "west": (-1, 0, 0), "east": (1, 0, 0)}
_OPPOSITE = {"down": "up", "up": "down", "north": "south", "south": "north", "west": "east", "east": "west"}


def _empty(stack) -> bool:
    return stack is None or stack.is_empty


def disabled_slots(container) -> set:
    return {int(i) for i in container.extra.get("disabled_slots", []) if 0 <= int(i) < GRID}


def is_disabled(container, slot: int) -> bool:
    """CrafterBlockEntity.isSlotDisabled."""
    return 0 <= slot < GRID and slot in disabled_slots(container)


def set_slot_state(container, slot: int, enabled: bool) -> bool:
    """CrafterBlockEntity.setSlotState: only an empty slot can be switched."""
    if not 0 <= slot < GRID or not _empty(container.items[slot]):
        return False
    disabled = disabled_slots(container)
    if enabled:
        disabled.discard(slot)
    else:
        disabled.add(slot)
    if disabled:
        container.extra["disabled_slots"] = sorted(disabled)
    else:
        container.extra.pop("disabled_slots", None)
    return True


def slot_accepts(container, slot: int) -> bool:
    """CrafterSlot.mayPlace (players): any item, unless the slot is disabled."""
    return not is_disabled(container, slot)


def can_place_item(container, slot: int, stack) -> bool:
    """CrafterBlockEntity.canPlaceItem (hoppers and other crafters): not into a disabled or full
    slot, and not onto a stack while a later enabled slot is empty or holds fewer of the item."""
    if is_disabled(container, slot):
        return False
    current = container.items[slot]
    if _empty(current):
        return True
    if current.count >= current.max_stack_size:
        return False
    for later in range(slot + 1, GRID):
        if is_disabled(container, later):
            continue
        other = container.items[later]
        if _empty(other) or (other.count < current.count and other.can_stack_with(current)):
            return False
    return True


def comparator_signal(container) -> int:
    """CrafterBlockEntity.getRedstoneSignal: filled or disabled slots."""
    return sum(1 for slot in range(GRID)
               if not _empty(container.items[slot]) or is_disabled(container, slot))


def result_for(container):
    """CrafterMenu.refreshRecipeResult / CrafterBlock.getPotentialResults: the first crafting
    recipe for the grid (of the special recipes only suspicious stew)."""
    from .crafting import crafted_nbt, match_crafting_grid
    from .inventory import ItemStack
    names = ["" if _empty(stack) else stack.item_id for stack in container.items[:GRID]]
    found = match_crafting_grid(names, 3)
    if found is None:
        return None
    item_id, count = found
    return ItemStack(item_id, int(count), nbt=crafted_nbt(names, item_id))


def remaining_items(container) -> list:
    """CraftingRecipe.getRemainingItems: the crafting remainders of the used items."""
    from .crafting import CRAFTING_REMAINDERS
    from .inventory import ItemStack
    out = []
    for stack in container.items[:GRID]:
        if not _empty(stack) and stack.item_id in CRAFTING_REMAINDERS:
            out.append(ItemStack(CRAFTING_REMAINDERS[stack.item_id], 1))
    return out


def properties(container, state) -> dict:
    """The menu's data slots: 0-8 slot disabled, 9 triggered."""
    from .simple_interactions import _name_props
    props = {slot: 1 if is_disabled(container, slot) else 0 for slot in range(GRID)}
    props[9] = 1 if state is not None and _name_props(state)[1].get("triggered") == "true" else 0
    return props


def window_slots(container, inventory) -> list:
    """Every window slot in protocol order: the grid, the player's main inventory and hotbar,
    then the result."""
    slots = list(container.items[:GRID])
    if inventory is not None:
        slots.extend(inventory.get_slot(i) for i in range(9, 36))
        slots.extend(inventory.get_slot(i) for i in range(9))
    slots.append(result_for(container))
    return slots


# ---------------------------------------------------------------- the menu

def _viewers(server, pos) -> list:
    players = server.get_online_players() if hasattr(server, "get_online_players") else []
    return [p for p in players if getattr(p, "_open_window_id", None) is not None
            and getattr(p, "_open_container_type", None) == "block"
            and tuple(getattr(p, "_open_container_pos", ()) or ()) == tuple(pos)]


async def sync_viewers(server, pos, container) -> None:
    """broadcastChanges: everyone with this crafter open sees the grid, result and slot states."""
    from .editing import get_world_block
    from .enchanting_window import send_properties
    from .inventory_interactions import _sync_open_container
    state = get_world_block(server, *pos)
    for viewer in _viewers(server, pos):
        await send_properties(viewer, viewer._open_window_id, properties(container, state))
        await _sync_open_container(viewer, viewer._open_window_id)


def _notify_comparators(server, pos) -> None:
    engine = getattr(server, "redstone_engine", None)
    if engine is not None:
        engine.on_container_changed(*pos)


async def handle_slot_state_changed(conn, payload: bytes, server) -> None:
    """Serverbound Container Slot State Changed (ServerGamePacketListenerImpl
    .handleContainerSlotStateChanged): slot id, container id, new state."""
    from protocol.data_types import read_boolean, read_varint
    slot, offset = read_varint(payload, 0)
    window_id, offset = read_varint(payload, offset)
    enabled, _ = read_boolean(payload, offset)
    if conn.gamemode == "spectator" or getattr(conn, "_open_window_id", None) != window_id:
        return
    from .inventory_interactions import _open_container
    opened = _open_container(conn, window_id)
    if opened is None or opened[0] != "block" or getattr(opened[1], "type", "") != CRAFTER:
        return
    pos = tuple(conn._open_container_pos)
    if set_slot_state(opened[1], slot, enabled):
        _notify_comparators(server, pos)
    await sync_viewers(server, pos, opened[1])


# ---------------------------------------------------------------- crafting

def _front(state) -> str:
    from .simple_interactions import _name_props
    orientation = _name_props(state)[1].get("orientation", "north_up")
    return orientation.split("_", 1)[0]


def _target(server, pos):
    """HopperBlockEntity.getContainerAt: a block container, else a container minecart there.
    Returns (slot records as NativeRedstoneEngine._block_slots gives them, container lookup)."""
    from .block_behavior import container_manager, container_view
    from .rs.native import NativeRedstoneEngine
    view = container_view(*pos)
    if view is not None:
        return view, lambda okind, a, b, c: container_manager.get_container(a, b, c), NativeRedstoneEngine._block_slots
    from .minecart import container_minecarts_at
    carts = container_minecarts_at(server, *pos)
    if carts:
        cart = carts[0]
        records = lambda view, p, face: [(1, cart.entity_id, 0, 0, i, s, 5)  # noqa: E731
                                         for i, s in enumerate(cart.container.items)]
        return cart.container, lambda okind, a, b, c: cart.container, records
    return None, None, None


def _accepts(container, slot: int, stack, flags: int) -> bool:
    """Slot flags from NativeRedstoneEngine._block_slots: 1 any item, 2 checked per item."""
    if flags & 1:
        return True
    if flags & 2:
        from .rs.native import slot_accepts_through_face
        return slot_accepts_through_face(container, slot, stack)
    return False


def _try_insert(records, owner, stack) -> int:
    """HopperBlockEntity.addItem: fill the face's slots in order; returns what is left."""
    left = stack.count
    for okind, a, b, c, slot, current, flags in records:
        if left <= 0:
            break
        container = owner(okind, a, b, c)
        if container is None or not _accepts(container, slot, stack, flags):
            continue
        current = container.items[slot]
        limit = min(64, stack.max_stack_size)
        if _empty(current):
            moved = min(left, limit)
            placed = stack.copy()
            placed.count = moved
            container.items[slot] = placed
        elif current.can_stack_with(stack) and current.count < limit:
            moved = min(left, limit - current.count)
            current.count += moved
        else:
            continue
        left -= moved
    return left


async def _spawn(server, stack, pos, front) -> None:
    """DefaultDispenseItemBehavior.spawnItem(level, stack, 6, direction, centre + 0.7 * direction)."""
    from handlers.play.entities import broadcast_entity_spawn
    dx, dy, dz = _VEC[front]
    x, y, z = pos[0] + 0.5 + dx * 0.7, pos[1] + 0.5 + dy * 0.7, pos[2] + 0.5 + dz * 0.7
    y -= 0.125 if front in ("up", "down") else 0.15625
    entity = server.entity_manager.create_item(x, y, z, item_name=stack.item_id, count=stack.count, stack=stack)
    speed = random.random() * 0.1 + 0.2
    spread = 0.0172275 * 6

    def triangle(mean):
        return mean + spread * (random.random() - random.random())

    entity.vx, entity.vy, entity.vz = triangle(dx * speed), triangle(0.2), triangle(dz * speed)
    await broadcast_entity_spawn(server, entity)


async def _dispense(server, pos, state, stack) -> None:
    """CrafterBlock.dispenseItem."""
    from handlers.play.blocks import _broadcast_world_event
    front = _front(state)
    dx, dy, dz = _VEC[front]
    target_pos = (pos[0] + dx, pos[1] + dy, pos[2] + dz)
    view, owner, slots_of = _target(server, target_pos)
    remaining = stack.copy()
    if view is not None:
        records = slots_of(view, target_pos, _DIRECTIONS.index(_OPPOSITE[front]))
        if getattr(view, "type", "") == CRAFTER or remaining.count > min(64, remaining.max_stack_size):
            while remaining.count > 0:          # one at a time (crafters spread them out)
                one = remaining.copy()
                one.count = 1
                if _try_insert(records, owner, one) > 0:
                    break
                remaining.count -= 1
                records = slots_of(view, target_pos, _DIRECTIONS.index(_OPPOSITE[front]))
        else:
            remaining.count = _try_insert(records, owner, remaining)
        _notify_comparators(server, target_pos)
    if remaining.count > 0:
        await _spawn(server, remaining, pos, front)
        await _broadcast_world_event(server, LEVEL_EVENT_CRAFT, *pos, 0)
        await _broadcast_world_event(server, LEVEL_EVENT_SHOOT, *pos, _DIRECTIONS.index(front))


async def craft(server, pos) -> None:
    """CrafterBlock.dispenseFrom (the scheduled tick after it was triggered)."""
    from handlers.play.blocks import _broadcast_world_event
    from .block_behavior import container_manager
    from .editing import get_world_block
    from .simple_interactions import _set, _with
    pos = tuple(pos)
    state = get_world_block(server, *pos)
    container = container_manager.get_container(*pos)
    if state is None or container is None or container.type != CRAFTER:
        if state is not None:
            await _broadcast_world_event(server, LEVEL_EVENT_FAIL, *pos, 0)
        return
    result = result_for(container)
    if result is None:
        await _broadcast_world_event(server, LEVEL_EVENT_FAIL, *pos, 0)
        return
    container.extra["crafting_ticks"] = CRAFTING_TICKS
    state = _with(state, crafting="true")
    await _set(server, *pos, state)
    leftovers = remaining_items(container)
    from .advancement_triggers import fire
    for player in server.get_online_players():
        if max(abs(player.x - pos[0] - 0.5), abs(player.y - pos[1] - 0.5), abs(player.z - pos[2] - 0.5)) <= 8.5:
            fire(player, "crafter_recipe_crafted", server, recipe=result.item_id)     # one recipe per result here
    await _dispense(server, pos, state, result)
    for stack in leftovers:
        await _dispense(server, pos, state, stack)
    for slot in range(GRID):
        stack = container.items[slot]
        if not _empty(stack):
            stack.count -= 1
            if stack.count <= 0:
                container.items[slot] = None
    _notify_comparators(server, pos)
    await sync_viewers(server, pos, container)


async def tick_crafter(server, pos, container) -> None:
    """CrafterBlockEntity.serverTick: crafting goes back to false when the countdown ends."""
    ticks = int(container.extra.get("crafting_ticks", 0)) - 1
    if ticks < 0:
        return
    if ticks == 0:
        container.extra.pop("crafting_ticks", None)
        from .editing import get_world_block
        from .simple_interactions import _name_props, _set, _with
        state = get_world_block(server, *pos)
        if state is not None and _name_props(state)[0] == "minecraft:crafter":
            await _set(server, *pos, _with(state, crafting="false"))
    else:
        container.extra["crafting_ticks"] = ticks


class CrafterBehavior:
    """CrafterBlock.useWithoutItem: open the crafter menu."""

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        from .block_behavior import container_manager
        from .editing import get_world_block
        from .enchanting_window import send_properties
        from .inventory import send_container_content, send_open_container
        if conn.gamemode == "spectator":
            return True
        container = container_manager.get_or_create(x, y, z, CRAFTER)
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = "block"
        await send_open_container(conn, window_id, MENU, {"translate": TITLE})
        await send_properties(conn, window_id, properties(container, get_world_block(server, x, y, z)))
        await send_container_content(conn, window_id, window_slots(container, getattr(conn, "inventory_obj", None)))
        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True

    @staticmethod
    async def on_place(conn, server, x, y, z, face) -> bool:
        return True

    @staticmethod
    async def on_step_on(conn, server, x, y, z) -> None:
        return


def register(behaviors: dict) -> None:
    behaviors["minecraft:crafter"] = CrafterBehavior()
