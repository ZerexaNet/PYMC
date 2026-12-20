"""Stonecutter, grindstone and smithing table menus (block audit 1f-1)."""

import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


class _Base(unittest.TestCase):
    block = "stonecutter"

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        container_manager.containers.clear()
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.world_events, self.orbs = [], [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append(sound)

        self.server.play_sound = play_sound
        self.server.entity_manager.create_experience_orb = lambda x, y, z, n: self.orbs.append(n)
        import handlers.play.blocks as hb
        self._saved_we = hb._broadcast_world_event

        async def world_event(server, event, x, y, z, data=0):
            self.world_events.append(event)

        hb._broadcast_world_event = world_event
        self.a.put(self.server, *P, self.a.S(self.block))
        self.conn = self.open()

    def tearDown(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        hb._broadcast_world_event = self._saved_we
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    def open(self):
        import handlers.play.blocks as hb
        from world.inventory import ItemStack  # noqa: F401
        conn = self.a.conn(None, pos=(0.5, 64.0, -2.5))
        conn.uuid = uuid.uuid4()
        conn.experience_level = 0
        self.server.get_online_players = lambda: [conn]
        self.a.run(hb._use_item_on(conn, self.server, 0, *P, 2, (0.5, 0.5, 0.0)))
        return conn

    @property
    def box(self):
        from world.block_behavior import container_manager
        return container_manager.get_container(*P)

    def give(self, slot, item, count=1, damage=0, nbt=None):
        from world.inventory import ItemStack
        self.conn.inventory_obj.set_slot(slot, ItemStack(item, count, damage, nbt))

    def click(self, slot, button=0, mode=0):
        from handlers.play import _handle_click_container
        from protocol.data_types import write_byte, write_short, write_varint
        from world.inventory import encode_slot_entry
        payload = b"".join((write_varint(self.conn._open_window_id), write_varint(0), write_short(slot),
                            write_byte(button), write_varint(mode), write_varint(0), encode_slot_entry(None)))
        self.a.run(_handle_click_container(self.conn, payload, self.server))

    def button(self, button):
        from protocol.data_types import write_ubyte, write_varint
        from world.enchanting_window import handle_enchant_button
        self.a.run(handle_enchant_button(self.conn, write_ubyte(self.conn._open_window_id) + write_varint(button),
                                         self.server))

    def close(self):
        from handlers.play import _handle_close_container
        from protocol.data_types import write_ubyte
        self.a.run(_handle_close_container(self.conn, write_ubyte(self.conn._open_window_id), self.server))

    def slot(self, slot):
        stack = self.conn.inventory_obj.get_slot(slot)
        return None if stack is None or stack.is_empty else (stack.item_id.split(":")[1], stack.count)

    def cursor(self):
        stack = self.conn.inventory_obj.carried_item
        return None if stack is None or stack.is_empty else (stack.item_id.split(":")[1], stack.count)


class StonecutterTests(_Base):
    block = "stonecutter"

    def test_opens_the_stonecutter_menu(self):
        from protocol.packet_map import get_clientbound_packet
        self.assertIn(get_clientbound_packet(767, "open_screen"), self.conn.sent)
        self.assertEqual(self.box.type, "stonecutter")
        self.assertEqual(len(self.box.items), 2)

    def test_recipe_list_follows_the_client_order(self):
        from world.workstations import stonecutter_recipes
        results = [r["result"][0].split(":")[1] for r in stonecutter_recipes("minecraft:stone")]
        self.assertEqual(results, ["chiseled_stone_bricks", "stone_brick_slab", "stone_brick_stairs",
                                   "stone_brick_wall", "stone_bricks", "stone_slab", "stone_stairs"])

    def test_pick_a_recipe_and_cut(self):
        self.give(9, "minecraft:stone", 3)
        self.click(2, mode=1)                       # shift: main inventory -> the input slot
        self.assertEqual(self.box.items[0].count, 3)
        self.assertIsNone(self.box.items[1])
        self.button(5)                              # stone_slab
        self.assertEqual((self.box.items[1].item_id, self.box.items[1].count), ("minecraft:stone_slab", 2))
        self.click(1)                               # take onto the cursor
        self.assertEqual(self.cursor(), ("stone_slab", 2))
        self.assertEqual(self.box.items[0].count, 2)
        self.assertEqual(self.box.items[1].count, 2)  # the selection stays while the input is stone
        self.assertEqual(self.sounds, ["minecraft:ui.stonecutter.take_result"])
        self.conn.inventory_obj.carried_item = None
        self.click(1, mode=1)                       # shift: cut everything left
        self.assertIsNone(self.box.items[0])
        self.assertIsNone(self.box.items[1])
        self.assertEqual(self.slot(8), ("stone_slab", 4))   # moveItemStackTo(reverse): the hotbar's end first

    def test_invalid_buttons_and_items_without_recipes(self):
        self.give(9, "minecraft:dirt", 1)
        self.click(2, mode=1)                       # no recipe: main inventory -> hotbar instead
        self.assertIsNone(self.box.items[0])
        self.assertEqual(self.slot(0), ("dirt", 1))
        self.give(10, "minecraft:stone", 1)
        self.click(3, mode=1)
        self.button(99)
        self.assertIsNone(self.box.items[1])

    def test_closing_gives_the_input_back(self):
        self.give(9, "minecraft:granite", 4)
        self.click(2, mode=1)
        self.button(0)
        self.close()
        self.assertEqual(self.slot(0), ("granite", 4))     # placeItemBackInInventory: first free slot
        self.assertEqual(self.box.items, [None, None])

    def test_hoppers_do_not_see_it(self):
        from world.block_behavior import container_view
        self.assertIsNone(container_view(*P))


class GrindstoneTests(_Base):
    block = "grindstone"

    def test_removes_enchantments_but_keeps_curses(self):
        self.give(9, "minecraft:diamond_sword", 1, 10, {"enchantments": {"sharpness": 5, "vanishing_curse": 1},
                                                         "repair_cost": 7})
        self.click(3, mode=1)                       # shift into the first input slot
        result = self.box.items[2]
        self.assertEqual(result.nbt, {"enchantments": {"vanishing_curse": 1}, "repair_cost": 1})
        self.assertEqual(result.damage, 10)
        self.click(2)
        self.assertEqual(self.cursor(), ("diamond_sword", 1))
        self.assertEqual(self.box.items, [None, None, None])
        self.assertEqual(len(self.orbs), 1)
        self.assertTrue(23 <= self.orbs[0] <= 45)   # sharpness V min cost 45: ceil(45/2) + nextInt(23)
        self.assertEqual(self.world_events, [1042])

    def test_merges_two_damaged_tools(self):
        self.give(9, "minecraft:iron_pickaxe", 1, 200)
        self.give(10, "minecraft:iron_pickaxe", 1, 100)
        self.click(3, mode=1)
        self.click(4, mode=1)
        self.assertEqual(self.box.items[2].damage, 38)          # 250 - (50 + 150 + 12)
        self.assertEqual(self.orbs, [])

    def test_refuses_plain_items_and_stacks(self):
        from world.inventory import ItemStack
        from world.workstations import grindstone_result
        self.give(9, "minecraft:stone", 5)
        self.click(3, mode=1)
        self.assertEqual(self.box.items[:2], [None, None])
        self.assertIsNone(grindstone_result(ItemStack("minecraft:iron_pickaxe", 1, 5), None))  # nothing to remove
        self.assertIsNone(grindstone_result(ItemStack("minecraft:iron_pickaxe", 1), ItemStack("minecraft:iron_axe", 1)))
        book = grindstone_result(ItemStack("minecraft:enchanted_book", 1, 0, {"stored_enchantments": {"mending": 1}}),
                                 None)
        self.assertEqual((book.item_id, book.nbt), ("minecraft:book", {}))

    def test_breaking_drops_the_inputs_not_the_result(self):
        self.give(9, "minecraft:golden_sword", 1, 0, {"enchantments": {"sharpness": 1}})
        self.click(3, mode=1)
        self.assertIsNotNone(self.box.items[2])
        self.a.dig(self.server, P, "minecraft:diamond_pickaxe")
        self.assertEqual([e.item_name for e in self.entities if e.item_name != "minecraft:grindstone"],
                         ["minecraft:golden_sword"])

    def test_result_slot_takes_no_items(self):
        from world.inventory import ItemStack
        self.conn.inventory_obj.carried_item = ItemStack("minecraft:iron_sword", 1)
        self.click(2)
        self.assertIsNone(self.box.items[2])
        self.assertEqual(self.cursor(), ("iron_sword", 1))


class SmithingTests(_Base):
    block = "smithing_table"

    def fill(self, template, base, addition, base_damage=0, base_nbt=None):
        self.give(9, template, 2)
        self.give(10, base, 1, base_damage, base_nbt)
        self.give(11, addition, 3)
        for slot in (4, 5, 6):                       # window slots of player 9, 10, 11
            self.click(slot, mode=1)

    def test_netherite_upgrade_keeps_the_components(self):
        self.fill("minecraft:netherite_upgrade_smithing_template", "minecraft:diamond_sword", "minecraft:netherite_ingot",
                  12, {"enchantments": {"sharpness": 3}})
        self.assertEqual([s.item_id.split(":")[1] for s in self.box.items[:3]],
                         ["netherite_upgrade_smithing_template", "diamond_sword", "netherite_ingot"])
        result = self.box.items[3]
        self.assertEqual((result.item_id, result.damage, result.nbt),
                         ("minecraft:netherite_sword", 12, {"enchantments": {"sharpness": 3}}))
        self.click(3)
        self.assertEqual(self.cursor(), ("netherite_sword", 1))
        self.assertEqual([s.count if s else None for s in self.box.items], [1, None, 2, None])
        self.assertEqual(self.world_events, [1044])

    def test_armor_trim_and_its_slot_component(self):
        from world.inventory import decode_slot_entry, encode_slot_entry
        self.fill("minecraft:coast_armor_trim_smithing_template", "minecraft:iron_chestplate", "minecraft:gold_ingot")
        result = self.box.items[3]
        self.assertEqual(result.nbt["trim"], {"material": "minecraft:gold", "pattern": "minecraft:coast"})
        data = encode_slot_entry(result) + b"\x07"
        back, offset = decode_slot_entry(data, 0)
        self.assertEqual(back.nbt, result.nbt)
        self.assertEqual(offset, len(data) - 1)
        from world.workstations import smithing_result
        self.assertIsNone(smithing_result(self.box.items[0], result, self.box.items[2]))   # the same trim again

    def test_slots_take_only_recipe_parts(self):
        self.give(9, "minecraft:stone", 1)
        self.click(4, mode=1)                       # fits no input: main inventory -> hotbar
        self.assertEqual(self.box.items, [None, None, None, None])
        self.assertEqual(self.slot(0), ("stone", 1))
        from world.inventory import ItemStack
        from world.inventory_interactions import _may_place
        self.assertFalse(_may_place(self.conn, ("block", 0), ItemStack("minecraft:diamond_sword", 1)))
        self.assertTrue(_may_place(self.conn, ("block", 1), ItemStack("minecraft:diamond_sword", 1)))
        self.assertTrue(_may_place(self.conn, ("block", 2), ItemStack("minecraft:netherite_ingot", 1)))


if __name__ == "__main__":
    unittest.main()
