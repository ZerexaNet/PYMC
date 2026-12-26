"""Dropped items keep their data: Q, death and a broken hopper minecart."""

import asyncio
import types
from unittest import mock

from tests.test_food import Base as FoodBase
from world.entities import EntityManager
from world.inventory import ItemStack, container_contents, set_container_contents
from world.item_properties import add_enchantment


def sword():
    stack = ItemStack("minecraft:diamond_sword", 1, damage=100)
    add_enchantment(stack, "minecraft:sharpness", 5)
    return stack


class Drops(FoodBase):
    def setUp(self):
        super().setUp()
        ids = iter(range(100, 9999))
        self.server.get_next_entity_id = lambda: next(ids)
        with mock.patch("world.ai_native.NativeMobAiEngine", side_effect=OSError):
            self.server.entity_manager = EntityManager(self.server)

    def player(self, *args, **values):
        conn = super().player(*args, **values)
        conn.tracked_entities = set()
        conn.experience_level = conn.experience_total = 0
        conn.experience_progress = 0.0
        return conn

    def dropped(self):
        return [entity.item_stack() for entity in self.server.entity_manager.of_kind("item")]

    def assertSame(self, stack, wanted):
        self.assertEqual(stack.to_dict(), wanted.to_dict())

    def q(self, conn, times=1, whole=False):
        from handlers.play.blocks import _drop_held_item

        async def run():
            for _ in range(times):
                _drop_held_item(conn, self.server, whole)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        self.a.run(run())

    def die(self, conn):
        from handlers.play.join import _drop_player_inventory
        self.a.run(_drop_player_inventory(conn, self.server))

    def test_q_keeps_the_data_and_so_does_picking_up(self):
        conn = self.player()
        conn.inventory_obj.set_slot(0, sword())
        self.q(conn)
        self.assertIsNone(self.slot(conn))
        self.assertSame(self.dropped()[0], sword())
        self.assertEqual(conn.inventory_obj.add_item(self.dropped()[0]), 0)
        self.assertSame(conn.inventory_obj.get_slot(0), sword())

    def test_quick_q_never_copies(self):
        conn = self.player("apple", 2)
        self.q(conn, times=4)
        self.assertEqual([s.count for s in self.dropped()], [1, 1])
        self.assertIsNone(self.slot(conn))

    def test_q_one_and_all(self):
        conn = self.player("apple", 5)
        self.q(conn)
        self.assertEqual(self.slot(conn), ("apple", 4))
        self.q(conn, whole=True)
        self.assertEqual(([s.count for s in self.dropped()], self.slot(conn)), ([1, 4], None))

    def test_death_keeps_the_data(self):
        conn = self.player()
        box = ItemStack("minecraft:shulker_box", 1)
        set_container_contents(box, [sword()] + [None] * 26)
        inv = conn.inventory_obj
        inv.set_slot(3, sword())
        inv.set_slot(40, box)
        inv.carried_item = ItemStack("minecraft:potion", 1, nbt={"potion": "minecraft:healing"})
        self.die(conn)
        by_id = {s.item_id.split(":")[1]: s for s in self.dropped()}
        self.assertEqual(set(by_id), {"diamond_sword", "shulker_box", "potion"})
        self.assertSame(by_id["diamond_sword"], sword())
        self.assertSame(container_contents(by_id["shulker_box"])[0], sword())
        self.assertEqual(by_id["potion"].nbt, {"potion": "minecraft:healing"})
        self.assertEqual((set(inv.slots), inv.carried_item), ({None}, None))

    def test_death_crafting_result_and_vanishing(self):
        conn = self.player()
        cursed = sword()
        add_enchantment(cursed, "minecraft:vanishing_curse", 1)
        conn.inventory_obj.slots[2] = cursed
        conn.inventory_obj.slots[41] = ItemStack("minecraft:oak_log", 1)
        conn.inventory_obj.slots[45] = ItemStack("minecraft:oak_planks", 4)
        self.die(conn)
        self.assertEqual([s.item_id for s in self.dropped()], ["minecraft:oak_log"])
        self.assertEqual(set(conn.inventory_obj.slots), {None})

    def test_hopper_minecart(self):
        from world.minecart import break_minecart
        cart = types.SimpleNamespace(x=0, y=64, z=0, alive=True, variant="hopper_minecart",
                                     container=types.SimpleNamespace(items=[sword()] + [None] * 4))
        break_minecart(self.server, cart)
        self.assertSame(self.dropped()[1], sword())
