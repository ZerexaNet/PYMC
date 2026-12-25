"""
Lectern (block audit 1f-3), from the decompiled 1.21.1 LecternBlock, LecternBlockEntity and
LecternMenu.

The book lives in the block container store (ContainerData type "lectern", items[0]) and the
page in ContainerData.extra["page"]; hoppers do not see it (the lectern is no Container). The
block state carries has_book and powered. A page turn powers the lectern for 2 ticks: the
redstone engines (world/rs/blocks.py Lectern, native/vanilla/behaviors.h Lectern) schedule the
tick when the state becomes powered. Comparators read comparator_signal through
world/rs/blocks.container_signal.

The menu (minecraft:lectern, window type 17) has one slot, the book, and one data slot, the
page; it has no player inventory slots. Buttons: 1 previous page, 2 next page, 3 take the
book, 100 + n go to page n.
"""

from __future__ import annotations

import math

from .simple_interactions import _Use, _consume, _event, _held, _set, _sound, _with

LECTERN = "lectern"
MENU = "minecraft:lectern"
TITLE = "container.lectern"
LEVEL_EVENT_PAGE_TURN = 1043           # LecternBlock.signalPageChange
BUTTON_PREV_PAGE = 1
BUTTON_NEXT_PAGE = 2
BUTTON_TAKE_BOOK = 3
BUTTON_PAGE_ONE = 100
READABLE = ("minecraft:writable_book", "minecraft:written_book")


def _lectern_books() -> set:
    """ItemTags.LECTERN_BOOKS."""
    from protocol.gamedata import load_data
    from .inventory import protocol_id_to_item_name
    tag = load_data("tags_767.json")["minecraft:item"].get("minecraft:lectern_books", [])
    return {protocol_id_to_item_name(i) for i in tag}


_BOOKS: set | None = None


def is_lectern_book(item_id: str) -> bool:
    global _BOOKS
    if _BOOKS is None:
        _BOOKS = _lectern_books()
    return item_id in _BOOKS


def page_count(stack) -> int:
    """LecternBlockEntity.getPageCount: written_book_content pages, else writable_book_content pages."""
    if stack is None or stack.is_empty:
        return 0
    nbt = stack.nbt or {}
    written = nbt.get("written_book_content")
    if isinstance(written, dict):
        return len(written.get("pages") or [])
    writable = nbt.get("writable_book_content")
    if isinstance(writable, dict):
        return len(writable.get("pages") or [])
    return 0


def book(container):
    stack = container.items[0] if container is not None and container.items else None
    return None if stack is None or stack.is_empty else stack


def page(container) -> int:
    return int(container.extra.get("page", 0)) if container is not None else 0


def comparator_signal(container) -> int:
    """LecternBlockEntity.getRedstoneSignal (LecternBlock.getAnalogOutputSignal with has_book)."""
    stack = book(container)
    pages = page_count(stack)
    fraction = page(container) / (pages - 1.0) if pages > 1 else 1.0
    readable = stack is not None and stack.item_id in READABLE
    return math.floor(fraction * 14.0) + (1 if readable else 0)


_STEP = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}


def book_drop_position(state, x, y, z) -> tuple:
    """LecternBlock.popBook: x + 0.5 + 0.25 * stepX, y + 1, z + 0.5 + 0.25 * stepZ of its facing."""
    from .simple_interactions import _name_props
    dx, dz = _STEP.get(_name_props(state)[1].get("facing"), (0, 0))
    return x + 0.5 + 0.25 * dx, y + 1.0, z + 0.5 + 0.25 * dz


def _clamp(value: int, low: int, high: int) -> int:
    """Mth.clamp: min(max(value, low), high), so a book without pages clamps to -1."""
    return min(max(value, low), high)


def _container(x, y, z):
    from .block_entities import ensure
    return ensure(x, y, z, "minecraft:lectern")


def _viewers(server, pos) -> list:
    players = server.get_online_players() if hasattr(server, "get_online_players") else []
    return [p for p in players if getattr(p, "_open_container_type", None) == LECTERN
            and tuple(getattr(p, "_open_container_pos", ()) or ()) == tuple(pos)]


def _notify_comparators(server, pos) -> None:
    """BlockEntity.setChanged: comparators next to it re-read the signal."""
    engine = getattr(server, "redstone_engine", None)
    if engine is not None:
        engine.on_container_changed(*pos)


async def _close_for(conn) -> None:
    """The menu is no longer valid (stillValid: the lectern has no book): the server closes it."""
    from protocol.data_types import write_ubyte
    from protocol.packet_map import get_clientbound_packet
    window_id = getattr(conn, "_open_window_id", None)
    if window_id is None:
        return
    packet_id = get_clientbound_packet(conn.protocol_version, "close_window")
    if packet_id is not None:
        await conn.send_packet(packet_id, write_ubyte(window_id))
    conn._open_window_id = None
    conn._open_container_pos = None
    conn._open_container_type = None


async def place_book(conn, server, pos, state) -> None:
    """LecternBlock.placeBook: the book goes in, has_book becomes true, the book sound plays."""
    held = _held(conn)
    container = _container(*pos)
    one = held.copy()
    one.count = 1
    container.items[0] = one
    container.extra["page"] = 0                     # LecternBlockEntity.setBook: page 0
    await _consume(conn)
    placed = _with(state, powered="false", has_book="true")
    await _set(server, *pos, placed)
    _event(server, "block_change", pos, conn, placed)
    await _sound(server, pos, "item.book.put")
    _notify_comparators(server, pos)


async def set_page(server, pos, container, wanted: int) -> bool:
    """LecternBlockEntity.setPage: clamp to the book, and on a change pulse the lectern
    (LecternBlock.signalPageChange) and tell everyone reading it."""
    new = _clamp(wanted, 0, page_count(book(container)) - 1)
    if new == page(container):
        return False
    container.extra["page"] = new
    _notify_comparators(server, pos)
    from .editing import get_world_block
    state = get_world_block(server, *pos)
    if state is not None:
        await _set(server, *pos, _with(state, powered="true"))
    from handlers.play.blocks import _broadcast_world_event
    await _broadcast_world_event(server, LEVEL_EVENT_PAGE_TURN, *pos, 0)
    from .enchanting_window import send_properties
    for viewer in _viewers(server, pos):
        await send_properties(viewer, viewer._open_window_id, {0: new})
    return True


async def remove_book(server, pos, container, viewers_to_close=True):
    """LecternBlockEntity.resetBook / LecternBlock.resetBookState: the book is gone, page 0,
    has_book and powered false. Returns the book."""
    stack = book(container)
    container.items[0] = None
    container.extra["page"] = 0
    from .editing import get_world_block
    state = get_world_block(server, *pos)
    if state is not None:
        emptied = _with(state, powered="false", has_book="false")
        await _set(server, *pos, emptied)
        _event(server, "block_change", pos, None, emptied)
    _notify_comparators(server, pos)
    if viewers_to_close:
        for viewer in _viewers(server, pos):
            await _close_for(viewer)
    return stack


async def handle_button(conn, server, container, button: int) -> bool:
    """LecternMenu.clickMenuButton."""
    from .block_entity_behaviors import _add_or_drop, _may_build
    pos = tuple(conn._open_container_pos)
    if button >= BUTTON_PAGE_ONE:
        await set_page(server, pos, container, button - BUTTON_PAGE_ONE)
        return True
    if button == BUTTON_PREV_PAGE:
        await set_page(server, pos, container, page(container) - 1)
        return True
    if button == BUTTON_NEXT_PAGE:
        await set_page(server, pos, container, page(container) + 1)
        return True
    if button == BUTTON_TAKE_BOOK:
        if not _may_build(conn):
            return False
        stack = await remove_book(server, pos, container)
        if stack is not None:
            await _add_or_drop(conn, server, stack)
        return True
    return False


async def open_menu(conn, server, pos, container) -> None:
    """LecternBlock.openScreen: the lectern menu with the book and the page."""
    from .block_behavior import container_manager
    from .enchanting_window import send_properties
    from .inventory import send_container_content, send_open_container
    window_id = container_manager.allocate_window_id()
    conn._open_window_id = window_id
    conn._open_container_pos = tuple(pos)
    conn._open_container_type = LECTERN
    await send_open_container(conn, window_id, MENU, {"translate": TITLE})
    await send_container_content(conn, window_id, [book(container)])
    await send_properties(conn, window_id, {0: page(container)})


class LecternBehavior(_Use):
    """LecternBlock.useItemOn / useWithoutItem."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        if props.get("has_book") == "true":
            # a menu provider: spectators can open it too (taking the book needs mayBuild)
            await open_menu(conn, server, (x, y, z), _container(x, y, z))
            return True
        held = _held(conn)
        if conn.gamemode != "spectator" and held is not None and is_lectern_book(held.item_id):
            await place_book(conn, server, (x, y, z), state)
            return True
        return False                       # PASS: an empty hand does nothing, other items are used


def register(behaviors: dict) -> None:
    behaviors["minecraft:lectern"] = LecternBehavior()
