"""Writing and signing books with the Edit Book packet (block audit 1f-5)."""

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


def _payload(slot, pages, title=None):
    from protocol.data_types import write_boolean, write_string, write_varint
    out = bytearray(write_varint(slot) + write_varint(len(pages)))
    for page in pages:
        out += write_string(page)
    out += write_boolean(title is not None)
    if title is not None:
        out += write_string(title)
    return bytes(out)


class EditBookTests(unittest.TestCase):
    def setUp(self):
        from world.inventory import ItemStack
        self.a = Auditor()
        self.conn = self.a.conn(None)
        self.conn.username = "Steve"
        self.inv = self.conn.inventory_obj
        self.inv.set_slot(0, ItemStack("minecraft:writable_book", 1))

    def edit(self, slot, pages, title=None):
        from world.books import handle_edit_book
        asyncio.run(handle_edit_book(self.conn, _payload(slot, pages, title), None))

    def test_packet_id(self):
        from protocol.packet_map import build_serverbound_reverse_map, get_serverbound_packet
        self.assertEqual(get_serverbound_packet(767, "edit_book"), 0x14)
        self.assertEqual(build_serverbound_reverse_map(767)[0x14], "edit_book")

    def test_write_pages(self):
        self.edit(0, ["hello", "world"])
        stack = self.inv.get_slot(0)
        self.assertEqual(stack.item_id, "minecraft:writable_book")
        self.assertEqual(stack.nbt["writable_book_content"], {"pages": [{"raw": "hello"}, {"raw": "world"}]})
        self.assertEqual(len(self.conn.sent), 1)  # Set Slot back to the client

    def test_sign(self):
        from world.books import literal_component_hex
        self.inv.get_slot(0).nbt = {"writable_book_content": {"pages": [{"raw": "old"}]}, "custom_name": "x"}
        self.edit(0, ["page one", "二"], title="My Book")
        stack = self.inv.get_slot(0)
        self.assertEqual(stack.item_id, "minecraft:written_book")
        self.assertNotIn("writable_book_content", stack.nbt)
        self.assertEqual(stack.nbt["custom_name"], "x")  # transmuteCopy keeps other components
        self.assertEqual(stack.nbt["written_book_content"], {
            "title": {"raw": "My Book"}, "author": "Steve", "generation": 0, "resolved": True,
            "pages": [{"raw": literal_component_hex("page one")}, {"raw": literal_component_hex("二")}]})

    def test_page_limit(self):
        self.edit(0, [str(i) for i in range(150)])
        self.assertEqual(len(self.inv.get_slot(0).nbt["writable_book_content"]["pages"]), 100)

    def test_offhand_and_bad_slots(self):
        from world.inventory import ItemStack
        self.inv.set_slot(40, ItemStack("minecraft:writable_book", 1))
        self.edit(40, ["off"])
        self.assertEqual(self.inv.get_slot(40).nbt["writable_book_content"]["pages"], [{"raw": "off"}])
        self.inv.set_slot(9, ItemStack("minecraft:writable_book", 1))
        self.edit(9, ["main"])  # not a hotbar slot
        self.assertFalse((self.inv.get_slot(9).nbt or {}).get("writable_book_content"))

    def test_needs_writable_book(self):
        from world.inventory import ItemStack
        self.inv.set_slot(1, ItemStack("minecraft:book", 1))
        self.edit(1, ["x"], title="t")
        self.assertEqual(self.inv.get_slot(1).item_id, "minecraft:book")
        self.assertEqual(self.conn.sent, [])

    def test_codec_limits(self):
        from world.books import parse_edit_book
        self.assertIsNone(parse_edit_book(_payload(0, ["x"] * 201)))
        self.assertIsNone(parse_edit_book(_payload(0, ["x" * 8193])))
        self.assertIsNone(parse_edit_book(_payload(0, ["x"], title="t" * 129)))
        self.assertEqual(parse_edit_book(_payload(0, ["x" * 8192], title="t" * 128))[0], 0)
        self.edit(0, ["y"] * 201)
        self.assertFalse((self.inv.get_slot(0).nbt or {}).get("writable_book_content"))

    def test_written_book_slot_encodes(self):
        from world.inventory import decode_slot_entry, encode_slot_entry
        self.edit(0, ["a", "😀"], title="T")
        data = encode_slot_entry(self.inv.get_slot(0))
        back, end = decode_slot_entry(data, 0)
        self.assertEqual(end, len(data))
        self.assertEqual(back.nbt["written_book_content"], self.inv.get_slot(0).nbt["written_book_content"])


class ModifiedUtf8Tests(unittest.TestCase):
    def test_round_trip_and_java_bytes(self):
        from protocol.nbt import decode_mutf8, encode_mutf8
        cases = {"abc": "616263", "中": "e4b8ad", "a\0b": "61c08062", "😀": "eda0bdedb880", "é": "c3a9"}
        for text, expected in cases.items():
            self.assertEqual(encode_mutf8(text).hex(), expected, text)
            self.assertEqual(decode_mutf8(bytes.fromhex(expected)), text)

    def test_nbt_string_tag(self):
        from protocol.nbt import decode_nbt, encode_nbt
        data = encode_nbt({"t": "x😀"}, with_type=True)
        tag, _ = decode_nbt(data, 0, with_type=True, with_name=False)
        self.assertIn("x😀", str(tag))


if __name__ == "__main__":
    unittest.main()
