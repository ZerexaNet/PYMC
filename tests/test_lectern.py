"""Lectern: books, pages, the page-turn pulse and comparator output (block audit 1f-3)."""

import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


def _book(pages=3, item="minecraft:writable_book"):
    from world.inventory import ItemStack
    return ItemStack(item, 1, 0, {"writable_book_content": {"pages": [{"raw": f"p{i}"} for i in range(pages)]}})


class _LecternBase(unittest.TestCase):
    native = False

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        container_manager.containers.clear()
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.world_events = [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append(sound)

        self.server.play_sound = play_sound
        import handlers.play.blocks as hb
        self._saved_we = hb._broadcast_world_event

        async def world_event(server, event, x, y, z, data=0):
            self.world_events.append(event)

        hb._broadcast_world_event = world_event
        self.a.put(self.server, *P, self.a.S("lectern", facing="north"))
        self.conn = self.a.conn(None, pos=(0.5, 64.0, -2.5))
        self.conn.uuid = uuid.uuid4()
        self.server.get_online_players = lambda: [self.conn]

    def tearDown(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        hb._broadcast_world_event = self._saved_we
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    # -- helpers
    def props(self, pos=P):
        name, props = self.a.blocks_of[self.a.get(self.server, *pos)]
        return props

    def use(self):
        import handlers.play.blocks as hb
        self.a.run(hb._use_item_on(self.conn, self.server, 0, *P, 2, (0.5, 0.5, 0.0)))

    def put_book(self, pages=3, item="minecraft:writable_book"):
        stack = _book(pages, item)
        self.conn.inventory_obj.set_slot(0, stack)
        self.use()

    def open(self):
        self.use()
        self.assertEqual(getattr(self.conn, "_open_container_type", None), "lectern")

    def button(self, button):
        from protocol.data_types import write_ubyte, write_varint
        from world.enchanting_window import handle_enchant_button
        self.a.run(handle_enchant_button(self.conn, write_ubyte(self.conn._open_window_id) + write_varint(button),
                                         self.server))

    @property
    def lectern(self):
        from world.block_behavior import container_manager
        return container_manager.get_container(*P)

    def tick(self, n=1):
        for _ in range(n):
            self.server.redstone_engine.tick()

    def sent_ids(self):
        return list(self.conn.sent)


class LecternTests(_LecternBase):

    def test_book_goes_in(self):
        self.put_book()
        self.assertEqual(self.props()["has_book"], "true")
        self.assertEqual(self.lectern.items[0].item_id, "minecraft:writable_book")
        self.assertIsNone(self.conn.inventory_obj.get_slot(0))
        self.assertIn("minecraft:item.book.put", self.sounds)

    def test_other_items_and_empty_hands_do_nothing(self):
        from world.inventory import ItemStack
        self.use()
        self.conn.inventory_obj.set_slot(0, ItemStack("minecraft:book", 1))      # not #lectern_books
        self.use()
        self.assertEqual(self.props()["has_book"], "false")
        self.assertIsNone(getattr(self.conn, "_open_container_type", None))

    def test_opens_the_menu_with_the_book(self):
        from protocol.packet_map import get_clientbound_packet
        self.put_book()
        self.conn.sent.clear()
        self.open()
        self.assertIn(get_clientbound_packet(767, "open_screen"), self.sent_ids())

    def test_turning_pages(self):
        self.put_book(3)
        self.open()
        self.button(2)                                  # next page
        self.assertEqual(self.lectern.extra["page"], 1)
        self.assertIn(1043, self.world_events)
        self.button(110)                                # page 11 clamps to the last page
        self.assertEqual(self.lectern.extra["page"], 2)
        self.button(1)
        self.button(1)
        self.button(1)                                  # no page before the first
        self.assertEqual(self.lectern.extra["page"], 0)
        self.assertEqual(self.world_events.count(1043), 4)

    def test_page_turn_pulse(self):
        self.put_book(3)
        self.open()
        self.button(2)
        self.assertEqual(self.props()["powered"], "true")
        self.tick()
        self.assertEqual(self.props()["powered"], "true")
        self.tick()
        self.assertEqual(self.props()["powered"], "false")

    def test_comparator_signal(self):
        from world.lectern import comparator_signal
        self.put_book(3)
        self.assertEqual(comparator_signal(self.lectern), 1)          # floor(0 / 2 * 14) + 1
        self.open()
        self.button(2)
        self.assertEqual(comparator_signal(self.lectern), 8)          # floor(1 / 2 * 14) + 1
        self.button(102)                                               # go to page 2
        self.assertEqual(comparator_signal(self.lectern), 15)

    def test_comparator_reads_the_lectern(self):
        # a comparator south of the lectern, facing north, takes it as its input
        comparator = (0, 64, 1)
        self.a.put(self.server, 0, 63, 1, self.a.S("stone"))
        self.put_book(3)
        state = self.a.S("comparator", facing="north")
        self.a.put(self.server, *comparator, state)
        self.server.redstone_engine.on_block_change(*comparator, 0, state)
        self.tick(4)
        self.assertEqual(self.server.redstone_engine.comparator_outputs().get(comparator), 1)
        self.open()
        self.button(2)
        self.tick(4)
        self.assertEqual(self.server.redstone_engine.comparator_outputs().get(comparator), 8)

    def test_empty_book_clamps_to_minus_one(self):
        from world.lectern import comparator_signal
        self.put_book(0)
        self.open()
        self.button(2)                                  # Mth.clamp(1, 0, -1) == -1
        self.assertEqual(self.lectern.extra["page"], -1)
        self.assertEqual(comparator_signal(self.lectern), 15)          # pages <= 1: full

    def test_take_the_book(self):
        from protocol.packet_map import get_clientbound_packet
        self.put_book(3)
        self.open()
        self.button(2)
        self.conn.sent.clear()
        self.button(3)
        self.assertEqual(self.props()["has_book"], "false")
        self.assertIsNone(self.lectern.items[0])
        self.assertEqual(self.lectern.extra["page"], 0)
        held = [s for s in self.conn.inventory_obj.slots if s and not s.is_empty]
        self.assertEqual([s.item_id for s in held], ["minecraft:writable_book"])
        self.assertIn(get_clientbound_packet(767, "close_window"), self.sent_ids())
        self.assertIsNone(self.conn._open_window_id)

    def test_adventure_players_cannot_take_it(self):
        self.put_book(3)
        self.conn.gamemode = "adventure"
        self.open()
        self.button(3)
        self.assertEqual(self.props()["has_book"], "true")

    def test_clicks_in_the_lectern_window_move_nothing(self):
        from handlers.play import _handle_click_container
        from protocol.data_types import write_byte, write_short, write_varint
        from world.inventory import encode_slot_entry
        self.put_book(3)
        self.open()
        payload = b"".join((write_varint(self.conn._open_window_id), write_varint(0), write_short(0),
                            write_byte(0), write_varint(0), write_varint(0), encode_slot_entry(None)))
        self.a.run(_handle_click_container(self.conn, payload, self.server))
        self.assertIsNotNone(self.lectern.items[0])
        carried = self.conn.inventory_obj.carried_item
        self.assertTrue(carried is None or carried.is_empty)

    def test_breaking_drops_the_book_above_its_front(self):
        self.put_book(3)
        self.a.dig(self.server, P, None)
        books = [e for e in self.entities if e.item_name == "minecraft:writable_book"]
        self.assertEqual(len(books), 1)
        self.assertEqual((books[0].x, books[0].y, books[0].z), (0.5, 65.0, 0.25))


class NativeLecternTests(_LecternBase):
    """The same pulse and comparator reading on the C++ redstone engine."""
    native = True

    def setUp(self):
        from world.rs import native
        if native.load_library() is None:
            self.skipTest("native redstone library not available")
        super().setUp()

    test_page_turn_pulse = LecternTests.test_page_turn_pulse
    test_comparator_reads_the_lectern = LecternTests.test_comparator_reads_the_lectern


class BookComponentTests(unittest.TestCase):

    def test_writable_book_round_trip(self):
        from world.inventory import decode_slot_entry, encode_slot_entry
        stack = _book(2)
        stack.nbt["writable_book_content"]["pages"][1]["filtered"] = "x"
        data = encode_slot_entry(stack)
        decoded, end = decode_slot_entry(data)
        self.assertEqual(end, len(data))
        self.assertEqual(decoded.nbt, stack.nbt)

    def test_written_book_round_trip(self):
        from protocol.nbt import encode_nbt
        from world.inventory import ItemStack, decode_slot_entry, encode_slot_entry
        from world.lectern import page_count
        page = encode_nbt({"text": "Hello"}, with_type=True).hex()
        stack = ItemStack("minecraft:written_book", 1, 0, {"written_book_content": {
            "title": {"raw": "T"}, "author": "A", "generation": 1, "pages": [{"raw": page}, {"raw": page}],
            "resolved": True}})
        data = encode_slot_entry(stack)
        decoded, end = decode_slot_entry(data)
        self.assertEqual(end, len(data))
        self.assertEqual(decoded.nbt, stack.nbt)
        self.assertEqual(page_count(decoded), 2)


if __name__ == "__main__":
    unittest.main()
