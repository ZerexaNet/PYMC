"""Loom and cartography table menus (block audit 1f-2)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.test_workstations import _Base  # noqa: E402


class LoomTests(_Base):
    block = "loom"
    # window slots: banner 0, dye 1, pattern 2, result 3, main inventory 4-30, hotbar 31-39

    def test_opens_the_loom_menu(self):
        from protocol.packet_map import get_clientbound_packet
        self.assertIn(get_clientbound_packet(767, "open_screen"), self.conn.sent)
        self.assertEqual(self.box.type, "loom")
        self.assertEqual(len(self.box.items), 4)

    def test_slots_take_only_their_item(self):
        from world.workstations import may_place
        self.assertTrue(may_place(self.box, 0, "minecraft:red_banner"))
        self.assertFalse(may_place(self.box, 0, "minecraft:red_dye"))
        self.assertTrue(may_place(self.box, 1, "minecraft:light_blue_dye"))
        self.assertFalse(may_place(self.box, 1, "minecraft:white_banner"))
        self.assertTrue(may_place(self.box, 2, "minecraft:creeper_banner_pattern"))
        self.assertFalse(may_place(self.box, 2, "minecraft:paper"))
        self.assertFalse(may_place(self.box, 3, "minecraft:white_banner"))

    def test_shift_click_sorts_banner_dye_and_pattern(self):
        self.give(9, "minecraft:white_banner", 2)
        self.give(10, "minecraft:red_dye", 5)
        self.give(11, "minecraft:flower_banner_pattern")
        self.give(12, "minecraft:stone", 4)
        for window_slot in (4, 5, 6, 7):
            self.click(window_slot, mode=1)
        self.assertEqual([s.item_id.split(":")[1] if s else None for s in self.box.items[:3]],
                         ["white_banner", "red_dye", "flower_banner_pattern"])
        self.assertEqual(self.slot(0), ("stone", 4))            # anything else: main inventory -> hotbar

    def test_pick_a_pattern_and_weave(self):
        from world.workstations import loom_patterns
        self.give(9, "minecraft:white_banner", 2)
        self.give(10, "minecraft:red_dye", 2)
        self.click(4, mode=1)
        self.click(5, mode=1)
        patterns = loom_patterns(None)
        self.assertEqual(patterns[0], "minecraft:square_bottom_left")
        self.assertIsNone(self.box.items[3])                    # no pattern chosen yet
        self.button(patterns.index("minecraft:cross"))
        result = self.box.items[3]
        self.assertEqual((result.item_id, result.count), ("minecraft:white_banner", 1))
        self.assertEqual(result.nbt["banner_patterns"], [{"pattern": "minecraft:cross", "color": "red"}])
        self.click(3)                                           # take one onto the cursor
        self.assertEqual(self.cursor(), ("white_banner", 1))
        self.assertEqual(self.box.items[0].count, 1)
        self.assertEqual(self.box.items[1].count, 1)
        self.assertIn("minecraft:ui.loom.take_result", self.sounds)
        # the choice stays while banner and dye remain
        self.assertEqual(self.box.menu_selected, patterns.index("minecraft:cross"))
        self.assertIsNotNone(self.box.items[3])

    def test_shift_click_weaves_until_the_inputs_run_out(self):
        from world.workstations import loom_patterns
        self.give(9, "minecraft:white_banner", 2)
        self.give(10, "minecraft:red_dye", 5)
        self.click(4, mode=1)
        self.click(5, mode=1)
        self.button(loom_patterns(None).index("minecraft:cross"))
        self.click(3, mode=1)                   # quickMoveStack repeats while the result slot holds it
        self.assertIsNone(self.box.items[0])
        self.assertEqual(self.box.items[1].count, 3)
        self.assertEqual(self.box.menu_selected, -1)
        woven = [s for s in self.conn.inventory_obj.slots if s and s.item_id == "minecraft:white_banner"]
        self.assertEqual(sum(s.count for s in woven), 2)
        self.assertTrue(all(s.nbt["banner_patterns"][0]["pattern"] == "minecraft:cross" for s in woven))

    def test_pattern_item_offers_its_own_pattern_and_is_kept(self):
        self.give(9, "minecraft:blue_banner")
        self.give(10, "minecraft:black_dye")
        self.give(11, "minecraft:creeper_banner_pattern")
        for window_slot in (4, 5, 6):
            self.click(window_slot, mode=1)
        self.assertEqual(self.box.menu_patterns, ["minecraft:creeper"])
        self.assertEqual(self.box.menu_selected, 0)             # a single choice is picked at once
        self.click(3, mode=1)
        self.assertIsNone(self.box.items[0])
        self.assertEqual(self.box.items[2].item_id, "minecraft:creeper_banner_pattern")
        self.assertEqual(self.box.menu_selected, -1)
        stack = next(s for s in self.conn.inventory_obj.slots if s and s.item_id == "minecraft:blue_banner")
        self.assertEqual(stack.nbt["banner_patterns"], [{"pattern": "minecraft:creeper", "color": "black"}])

    def test_no_seventh_layer(self):
        layers = [{"pattern": "minecraft:border", "color": "red"}] * 6
        self.give(9, "minecraft:white_banner", 1, nbt={"banner_patterns": layers})
        self.give(10, "minecraft:red_dye")
        self.give(11, "minecraft:globe_banner_pattern")
        for window_slot in (4, 5, 6):
            self.click(window_slot, mode=1)
        self.assertIsNone(self.box.items[3])
        self.assertEqual(self.box.menu_selected, -1)

    def test_close_returns_the_inputs(self):
        self.give(9, "minecraft:white_banner")
        self.give(10, "minecraft:red_dye")
        self.click(4, mode=1)
        self.click(5, mode=1)
        self.close()
        self.assertEqual(self.box.items, [None] * 4)
        held = sorted(s.item_id for s in self.conn.inventory_obj.slots if s and not s.is_empty)
        self.assertEqual(held, ["minecraft:red_dye", "minecraft:white_banner"])

    def test_banner_patterns_component_round_trip(self):
        from world.inventory import ItemStack, decode_slot_entry, encode_slot_entry
        layers = [{"pattern": "minecraft:creeper", "color": "red"}, {"pattern": "minecraft:border", "color": "black"}]
        data = encode_slot_entry(ItemStack("minecraft:white_banner", 1, 0, {"banner_patterns": layers}))
        # 1 added, 0 removed, then component 49: 2 layers of (banner_pattern id + 1, DyeColor id)
        self.assertTrue(data.endswith(bytes([1, 0, 49, 2, 5, 14, 2, 15])))
        stack, end = decode_slot_entry(data)
        self.assertEqual(end, len(data))
        self.assertEqual(stack.nbt["banner_patterns"], layers)


class CartographyTests(_Base):
    block = "cartography_table"
    # window slots: map 0, addition 1, result 2, main inventory 3-29, hotbar 30-38

    def setUp(self):
        from world import workstations
        self._maps = dict(workstations.MAP_DATA)
        super().setUp()

    def tearDown(self):
        from world import workstations
        workstations.MAP_DATA.clear()
        workstations.MAP_DATA.update(self._maps)
        super().tearDown()

    def map_with(self, addition, scale=0, locked=False, count=1):
        from world import workstations
        workstations.MAP_DATA[7] = {"scale": scale, "locked": locked}
        self.give(9, "minecraft:filled_map", 1, nbt={"map_id": 7})
        self.give(10, addition, count)
        self.click(3, mode=1)
        self.click(4, mode=1)

    def test_opens_the_cartography_menu(self):
        self.assertEqual(self.box.type, "cartography_table")
        self.assertEqual(len(self.box.items), 3)

    def test_slots_and_shift_click(self):
        from world.workstations import may_place
        self.assertTrue(may_place(self.box, 0, "minecraft:filled_map"))
        self.assertFalse(may_place(self.box, 0, "minecraft:paper"))
        for item in ("minecraft:paper", "minecraft:map", "minecraft:glass_pane"):
            self.assertTrue(may_place(self.box, 1, item))
        self.assertFalse(may_place(self.box, 1, "minecraft:glass"))
        self.give(9, "minecraft:dirt", 3)
        self.click(3, mode=1)
        self.assertEqual(self.slot(0), ("dirt", 3))

    def test_clone_with_an_empty_map(self):
        self.map_with("minecraft:map", count=3)
        result = self.box.items[2]
        self.assertEqual((result.item_id, result.count, result.nbt["map_id"]), ("minecraft:filled_map", 2, 7))
        self.click(2)                                           # pick it up
        self.assertEqual(self.cursor(), ("filled_map", 2))
        self.assertIsNone(self.box.items[0])
        self.assertEqual(self.box.items[1].count, 2)
        self.assertIn("minecraft:ui.cartography_table.take_result", self.sounds)

    def test_scale_and_lock(self):
        self.map_with("minecraft:paper")
        self.assertEqual(self.box.items[2].nbt["map_post_processing"], "scale")
        self.close()
        self.conn = self.open()
        self.map_with("minecraft:glass_pane")
        self.assertEqual(self.box.items[2].nbt["map_post_processing"], "lock")

    def test_no_result_for_a_locked_or_full_scale_map(self):
        self.map_with("minecraft:paper", scale=4)
        self.assertIsNone(self.box.items[2])
        self.close()
        self.conn = self.open()
        self.map_with("minecraft:glass_pane", locked=True)
        self.assertIsNone(self.box.items[2])

    def test_no_result_without_map_data(self):
        # PyMC keeps no MapItemSavedData yet; vanilla shows no result for such a map either
        self.give(9, "minecraft:filled_map", 1, nbt={"map_id": 99})
        self.give(10, "minecraft:map")
        self.click(3, mode=1)
        self.click(4, mode=1)
        self.assertIsNone(self.box.items[2])

    def test_map_components_round_trip(self):
        from world.inventory import ItemStack, decode_slot_entry, encode_slot_entry
        data = encode_slot_entry(ItemStack("minecraft:filled_map", 1, 0, {"map_id": 300, "map_post_processing": "lock"}))
        stack, end = decode_slot_entry(data)
        self.assertEqual(end, len(data))
        self.assertEqual(stack.nbt, {"map_id": 300, "map_post_processing": "lock"})


if __name__ == "__main__":
    unittest.main()
