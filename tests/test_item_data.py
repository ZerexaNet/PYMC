"""Items keep their durability and components through drops, pickups, hoppers and explosions;
a container's inventory goes away with its block."""

import types
import unittest

from world.block_behavior import container_manager
from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
from world.entities import ItemEntity
from world.inventory import ItemStack, PlayerInventory


def _sword():
    return ItemStack("minecraft:diamond_sword", 1, 900,
                     {"enchantments": {"sharpness": 5}, "custom_name": "Excalibur"})


class ItemEntityTests(unittest.TestCase):

    def test_entity_keeps_damage_and_components(self):
        sword = _sword()
        entity = ItemEntity(1, 0.0, 64.0, 0.0, sword.item_id, 1, sword.damage, sword.nbt)
        back = entity.as_stack()
        self.assertEqual((back.item_id, back.count, back.damage), ("minecraft:diamond_sword", 1, 900))
        self.assertEqual(back.nbt, sword.nbt)

    def test_entity_data_is_a_copy(self):
        sword = _sword()
        entity = ItemEntity(1, 0.0, 64.0, 0.0, sword.item_id, 1, sword.damage, sword.nbt)
        sword.nbt["enchantments"]["sharpness"] = 1            # the original changes later
        self.assertEqual(entity.as_stack().nbt["enchantments"]["sharpness"], 5)
        picked = entity.as_stack()
        picked.nbt["enchantments"]["sharpness"] = 2
        self.assertEqual(entity.as_stack().nbt["enchantments"]["sharpness"], 5)

    def test_pickup_into_inventory_keeps_everything(self):
        inv = PlayerInventory()
        entity = ItemEntity(1, 0.0, 64.0, 0.0, "minecraft:diamond_sword", 1, 900, _sword().nbt)
        self.assertEqual(inv.add_item(entity.as_stack(1)), 0)
        slot = next(s for s in inv.slots if s is not None and not s.is_empty)
        self.assertEqual(slot.damage, 900)
        self.assertEqual(slot.nbt["enchantments"], {"sharpness": 5})

    def test_stack_copy_is_deep(self):
        a = _sword()
        b = a.copy()
        b.nbt["enchantments"]["sharpness"] = 1
        self.assertEqual(a.nbt["enchantments"]["sharpness"], 5)


class ReplacedContainerTests(unittest.TestCase):

    def setUp(self):
        self.pos = (1000, 70, 1000)
        container_manager.remove_container(*self.pos)

    def tearDown(self):
        container_manager.remove_container(*self.pos)

    def test_take_contents_empties_and_forgets(self):
        container = container_manager.create_container(*self.pos, "chest")
        container.items[0] = _sword()
        container.items[5] = ItemStack("minecraft:cobblestone", 64)
        stacks = container_manager.take_contents(*self.pos)
        self.assertEqual(sorted(s.item_id for s in stacks), ["minecraft:cobblestone", "minecraft:diamond_sword"])
        self.assertIsNone(container_manager.get_container(*self.pos))

    def test_replacing_the_block_forgets_the_inventory(self):
        from world.editing import _forget_replaced_container
        chest = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:chest"]
        container_manager.create_container(*self.pos, "chest").items[0] = _sword()
        _forget_replaced_container(*self.pos, chest, chest + 3)       # same chest, other state: kept
        self.assertIsNotNone(container_manager.get_container(*self.pos))
        _forget_replaced_container(*self.pos, chest, BLOCK_NAME_TO_DEFAULT_STATE["minecraft:stone"])
        self.assertIsNone(container_manager.get_container(*self.pos))


if __name__ == "__main__":
    unittest.main()
