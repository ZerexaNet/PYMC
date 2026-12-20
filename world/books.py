"""Writing and signing books: the serverbound Edit Book packet.

Follows 1.21.1 ServerboundEditBookPacket and ServerGamePacketListenerImpl
.handleEditBook / updateBookContents / signBook:

* The packet holds a slot (VarInt), up to 200 pages (each a string of at most
  8192 characters) and an optional title (at most 128 characters). Vanilla
  fails to decode a packet over those limits and drops the player; here such a
  packet is ignored.
* The slot must be a hotbar slot (0-8) or the offhand (40), and the item there
  must be a writable book. At most 100 pages are kept.
* No title: the writable book's ``writable_book_content`` is replaced.
* A title: the book becomes a written book (``transmuteCopy``: count and the
  other components are kept), ``writable_book_content`` is removed and
  ``written_book_content`` is set to the title, the player's name as author,
  generation 0, each page as a literal text component, and resolved = true.

PyMC has no text filter, so every Filterable is raw only
(``Filterable.passThrough``), as vanilla does when filtering is off.
"""

from __future__ import annotations

import logging

from protocol.nbt import _encode_string

log = logging.getLogger(__name__)

WRITABLE_BOOK = "minecraft:writable_book"
WRITTEN_BOOK = "minecraft:written_book"
OFFHAND_SLOT = 40
MAX_PAGES_DECODED = 200     # ByteBufCodecs.list(200)
PAGE_MAX_CHARS = 8192       # ByteBufCodecs.stringUtf8(8192)
TITLE_MAX_CHARS = 128       # ByteBufCodecs.stringUtf8(128)
MAX_PAGES_KEPT = 100        # handleEditBook: stream().limit(100)


def literal_component_hex(text: str) -> str:
    """Component.literal(text) as network NBT: ComponentSerialization collapses a
    plain literal with no style to a bare String tag."""
    return (b"\x08" + _encode_string(text)).hex()


def _java_length(text: str) -> int:
    """String.length(): UTF-16 code units."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def parse_edit_book(payload: bytes):
    """(slot, pages, title or None), or None when the packet breaks the codec's limits."""
    from protocol.data_types import read_boolean, read_string, read_varint
    slot, offset = read_varint(payload, 0)
    count, offset = read_varint(payload, offset)
    if count < 0 or count > MAX_PAGES_DECODED:
        return None
    pages = []
    for _ in range(count):
        page, offset = read_string(payload, offset)
        if _java_length(page) > PAGE_MAX_CHARS:
            return None
        pages.append(page)
    has_title, offset = read_boolean(payload, offset)
    title = None
    if has_title:
        title, offset = read_string(payload, offset)
        if _java_length(title) > TITLE_MAX_CHARS:
            return None
    return slot, pages, title


def _valid_slot(slot: int) -> bool:
    """Inventory.isHotbarSlot(slot) || slot == 40."""
    return 0 <= slot <= 8 or slot == OFFHAND_SLOT


def update_book_contents(inventory, slot: int, pages: list[str]) -> bool:
    stack = inventory.get_slot(slot)
    if stack is None or stack.item_id != WRITABLE_BOOK:
        return False
    stack.nbt = dict(stack.nbt or {}, writable_book_content={"pages": [{"raw": p} for p in pages]})
    inventory.set_slot(slot, stack)
    return True


def sign_book(inventory, slot: int, title: str, pages: list[str], author: str) -> bool:
    stack = inventory.get_slot(slot)
    if stack is None or stack.item_id != WRITABLE_BOOK:
        return False
    signed = stack.copy()
    signed.item_id = WRITTEN_BOOK
    nbt = dict(signed.nbt or {})
    nbt.pop("writable_book_content", None)
    nbt["written_book_content"] = {
        "title": {"raw": title},
        "author": author,
        "generation": 0,
        "pages": [{"raw": literal_component_hex(p)} for p in pages],
        "resolved": True,
    }
    signed.nbt = nbt
    inventory.set_slot(slot, signed)
    return True


async def handle_edit_book(conn, payload: bytes, server) -> None:
    try:
        parsed = parse_edit_book(payload)
    except Exception:  # noqa: BLE001 - a malformed packet, as vanilla's decoder would reject
        log.debug("bad edit_book packet from %s", getattr(conn, "username", "?"))
        return
    if parsed is None:
        return
    slot, pages, title = parsed
    inventory = getattr(conn, "inventory_obj", None)
    if inventory is None or not _valid_slot(slot):
        return
    pages = pages[:MAX_PAGES_KEPT]
    if title is not None:
        changed = sign_book(inventory, slot, title, pages, getattr(conn, "username", ""))
    else:
        changed = update_book_contents(inventory, slot, pages)
    if changed:
        from .inventory import send_slot_update
        await send_slot_update(conn, slot)
