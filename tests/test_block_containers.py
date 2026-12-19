"""Block containers open their vanilla menus (block audit 1c): barrel, shulker boxes,
hopper, dispenser and dropper; barrel lids / shulker lids follow their viewers;
shulker boxes refuse shulker boxes; containers spill their contents in creative too."""

import asyncio
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


class ContainerMenuTests(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.actions = [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append((pos, sound))

        async def block_action(pos, block, event_id, param):
            self.actions.append((pos, block, event_id, param))

        self.server.play_sound = play_sound
        self.server._send_block_action = block_action
        self.menus = []

        async def open_screen(conn, window_id, window_type, title):
            self.menus.append((window_type, title.get("translate")))

        self._menu_patch = mock.patch("world.inventory.send_open_container", open_screen)
        self._menu_patch.start()
        self.contents = []

        async def content(conn, window_id, slots):
            self.contents.append(len(slots))

        self._content_patch = mock.patch("world.inventory.send_container_content", content)
        self._content_patch.start()

    def tearDown(self):
        self._content_patch.stop()
        self._menu_patch.stop()
        from world.block_behavior import container_manager
        container_manager.containers.clear()
        self._ctx.__exit__(None, None, None)

    def use(self, pos, conn=None, item=None):
        import handlers.play.blocks as hb
        conn = conn or self.a.conn(item)
        self.a.run(hb._use_item_on(conn, self.server, 0, *pos, 1, (0.5, 1.0, 0.5)))
        return conn

    def close(self, conn):
        from handlers.play import _handle_close_container
        from protocol.data_types import write_varint
        self.a.run(_handle_close_container(conn, write_varint(conn._open_window_id), self.server))

    def test_each_container_opens_its_menu(self):
        cases = {"barrel": ("minecraft:generic_9x3", "container.barrel", 27),
                 "hopper": ("minecraft:hopper", "container.hopper", 5),
                 "dispenser": ("minecraft:generic_3x3", "container.dispenser", 9),
                 "dropper": ("minecraft:generic_3x3", "container.dropper", 9),
                 "shulker_box": ("minecraft:shulker_box", "container.shulkerBox", 27),
                 "lime_shulker_box": ("minecraft:shulker_box", "container.shulkerBox", 27)}
        from world.block_behavior import container_manager
        pos = (0, 64, 0)
        for name, (menu, title, size) in cases.items():
            container_manager.containers.clear()
            self.a.put(self.server, *pos, self.a.S(name))
            self.menus.clear(), self.contents.clear()
            self.use(pos)
            self.assertEqual(self.menus, [(menu, title)], name)
            self.assertEqual(self.contents, [size + 36], name)

    def test_barrel_opens_for_the_first_viewer_and_closes_after_the_last(self):
        pos = (0, 64, 0)
        self.a.put(self.server, *pos, self.a.S("barrel"))
        first = self.use(pos)
        self.assertEqual(self.a.props_of(self.a.get(self.server, *pos))["open"], "true")
        second = self.a.conn()
        second.entity_id = 2
        self.use(pos, second)
        self.close(first)
        self.assertEqual(self.a.props_of(self.a.get(self.server, *pos))["open"], "true")
        self.close(second)
        self.assertEqual(self.a.props_of(self.a.get(self.server, *pos))["open"], "false")
        self.assertEqual([s for _, s in self.sounds], ["minecraft:block.barrel.open", "minecraft:block.barrel.close"])

    def test_leaving_the_game_closes_the_barrel(self):
        from world.block_behavior import close_block_menu
        pos = (0, 64, 0)
        self.a.put(self.server, *pos, self.a.S("barrel"))
        conn = self.use(pos)
        self.a.run(close_block_menu(conn, self.server))
        self.assertEqual(self.a.props_of(self.a.get(self.server, *pos))["open"], "false")

    def test_shulker_lid_counts_viewers_and_needs_room(self):
        pos = (0, 64, 0)
        self.a.put(self.server, *pos, self.a.S("red_shulker_box", facing="up"))
        self.a.put(self.server, 0, 65, 0, self.a.S("stone"))
        self.use(pos)
        self.assertEqual(self.menus, [])          # blocked: no menu, and nothing placed
        self.a.put(self.server, 0, 65, 0, self.a.S("torch"))
        conn = self.use(pos)
        self.assertEqual(len(self.menus), 1)
        self.close(conn)
        self.assertEqual([a[2:] for a in self.actions], [(1, 1), (1, 0)])
        self.assertEqual([s for _, s in self.sounds],
                         ["minecraft:block.shulker_box.open", "minecraft:block.shulker_box.close"])

    def test_shulker_box_refuses_shulker_boxes(self):
        from world.inventory import ItemStack
        from world.inventory_interactions import _click_basic, _click_number_key, _click_shift
        pos = (0, 64, 0)
        self.a.put(self.server, *pos, self.a.S("shulker_box", facing="up"))
        conn = self.use(pos)
        from world.block_behavior import container_manager
        box = container_manager.get_container(*pos)
        inv = conn.inventory_obj
        inv.carried_item = ItemStack("minecraft:blue_shulker_box", 1)
        _click_basic(conn, ("block", 0), 0)
        _click_basic(conn, ("block", 0), 1)
        self.assertIsNone(box.items[0])
        self.assertEqual(inv.carried_item.item_id, "minecraft:blue_shulker_box")
        inv.carried_item = ItemStack("minecraft:stone", 3)
        _click_basic(conn, ("block", 0), 0)
        self.assertEqual((box.items[0].item_id, box.items[0].count), ("minecraft:stone", 3))
        inv.set_slot(4, ItemStack("minecraft:shulker_box", 1))
        _click_number_key(conn, ("block", 1), 4)
        self.assertIsNone(box.items[1])
        _click_shift(conn, 1, ("player", 4))
        self.assertEqual(inv.get_slot(4).item_id, "minecraft:shulker_box")
        self.assertTrue(all(i is None or not i.item_id.endswith("shulker_box") for i in box.items))

    def test_hoppers_ask_before_filling_a_shulker_box(self):
        from world.block_behavior import ContainerData
        from world.rs.native import NativeRedstoneEngine
        box = ContainerData(type="shulker_box")
        flags = {r[6] for r in NativeRedstoneEngine._block_slots(box, (0, 64, 0), 1)}
        self.assertEqual(flags, {2 | 4})

    def test_creative_break_spills_the_contents(self):
        from world.block_behavior import container_manager
        from world.inventory import ItemStack
        pos = (0, 64, 0)
        self.a.put(self.server, *pos, self.a.S("barrel"))
        container_manager.get_or_create(*pos, "barrel").items[3] = ItemStack("minecraft:diamond", 5)
        self.a.dig(self.server, pos, None, "creative")
        self.assertEqual([(e.item_name, e.count) for e in self.entities], [("minecraft:diamond", 5)])


class ItemDataTests(ContainerMenuTests):
    """Item entities keep the whole stack (1c-2); shulker boxes keep their contents."""

    def test_each_container_opens_its_menu(self):        # covered above
        pass

    def fill_box(self, pos, name="purple_shulker_box"):
        from world.block_behavior import container_manager
        from world.inventory import ItemStack
        self.a.put(self.server, *pos, self.a.S(name, facing="up"))
        box = container_manager.get_or_create(*pos, "shulker_box")
        box.items[0] = ItemStack("minecraft:diamond", 7)
        box.items[5] = ItemStack("minecraft:diamond_sword", 1, damage=12, nbt={"enchantments": {"sharpness": 3}})
        return box

    def test_breaking_a_shulker_box_keeps_its_contents(self):
        from world.inventory import container_contents
        for mode in ("survival", "creative"):
            self.entities.clear()
            self.fill_box((0, 64, 0))
            self.a.dig(self.server, (0, 64, 0), None, mode)
            self.assertEqual([e.item_name for e in self.entities], ["minecraft:purple_shulker_box"], mode)
            inside = container_contents(self.entities[0].stack)
            self.assertEqual(len(inside), 6, mode)
            self.assertEqual((inside[0].item_id, inside[0].count), ("minecraft:diamond", 7))
            self.assertEqual((inside[5].damage, inside[5].nbt), (12, {"enchantments": {"sharpness": 3}}))
            self.assertTrue(all(i is None for i in inside[1:5]))

    def test_empty_shulker_box_breaks_cleanly(self):
        from world.block_behavior import container_manager
        self.a.put(self.server, 0, 64, 0, self.a.S("shulker_box", facing="up"))
        container_manager.get_or_create(0, 64, 0, "shulker_box")
        self.a.dig(self.server, (0, 64, 0), None, "creative")
        self.assertEqual(self.entities, [])
        self.a.put(self.server, 0, 64, 0, self.a.S("shulker_box", facing="up"))
        container_manager.get_or_create(0, 64, 0, "shulker_box")
        self.a.dig(self.server, (0, 64, 0), None, "survival")
        self.assertEqual([(e.item_name, e.stack.nbt) for e in self.entities], [("minecraft:shulker_box", {})])

    def test_placing_the_box_back_restores_its_contents(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        self.fill_box((0, 64, 0))
        self.a.dig(self.server, (0, 64, 0), None, "survival")
        conn = self.a.conn()
        conn.inventory_obj.set_slot(0, self.entities[0].stack)
        self.a.run(hb._use_item_on(conn, self.server, 0, 0, 63, -2, 1, (0.5, 1.0, 0.5)))
        self.assertEqual(self.a.name_of(self.a.get(self.server, 0, 64, -2)), "minecraft:purple_shulker_box")
        box = container_manager.get_container(0, 64, -2)
        self.assertEqual((box.items[0].item_id, box.items[0].count), ("minecraft:diamond", 7))
        self.assertEqual(box.items[5].nbt, {"enchantments": {"sharpness": 3}})

    def test_spilled_items_keep_their_components(self):
        from world.block_behavior import container_manager
        from world.inventory import ItemStack
        self.a.put(self.server, 0, 64, 0, self.a.S("barrel"))
        container_manager.get_or_create(0, 64, 0, "barrel").items[2] = ItemStack(
            "minecraft:iron_pickaxe", 1, damage=40, nbt={"enchantments": {"efficiency": 2}})
        self.a.dig(self.server, (0, 64, 0), None, "survival")
        spilled = [e for e in self.entities if e.item_name == "minecraft:iron_pickaxe"]
        self.assertEqual((spilled[0].stack.damage, spilled[0].stack.nbt), (40, {"enchantments": {"efficiency": 2}}))


class ItemComponentCodecTests(unittest.TestCase):
    def test_container_component_round_trip(self):
        from world.inventory import (ItemStack, container_contents, decode_slot_entry, encode_slot_entry,
                                     set_container_contents)
        box = ItemStack("minecraft:red_shulker_box", 1)
        set_container_contents(box, [None, ItemStack("minecraft:stone", 32), None,
                                     ItemStack("minecraft:potion", 1, nbt={"potion": "healing"}), None])
        raw = encode_slot_entry(box)
        back, end = decode_slot_entry(raw)
        self.assertEqual(end, len(raw))
        inside = container_contents(back)
        self.assertEqual([None if i is None else (i.item_id, i.count) for i in inside],
                         [None, ("minecraft:stone", 32), None, ("minecraft:potion", 1)])
        self.assertEqual(inside[3].nbt, {"potion": "healing"})

    def test_item_entity_keeps_its_stack(self):
        from types import SimpleNamespace
        from world.entities import EntityManager
        from world.inventory import ItemStack
        ids = iter(range(100, 200))
        manager = EntityManager(SimpleNamespace(get_next_entity_id=lambda: next(ids)))
        sword = ItemStack("minecraft:iron_sword", 1, damage=5, nbt={"enchantments": {"sharpness": 1}})
        entity = manager.create_item(0, 64, 0, item_name=sword.item_id, count=1, stack=sword)
        sword.damage = 99                                   # the entity keeps its own copy
        held = entity.item_stack()
        self.assertEqual((held.item_id, held.count, held.damage, held.nbt),
                         ("minecraft:iron_sword", 1, 5, {"enchantments": {"sharpness": 1}}))


if __name__ == "__main__":
    unittest.main()
