"""Vanilla recipe data (block audit 1f-0): world/data/recipes.json holds every 1.21.1 recipe, furnaces
and campfires cook by their own recipe types, and players get the Update Recipes packet."""

import asyncio
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import world.block_behavior  # noqa: E402,F401  (import order: block_behavior registers the behaviours)


class RecipeDataTests(unittest.TestCase):
    def test_every_vanilla_recipe_type_is_present(self):
        from world.crafting import vanilla_recipes
        data = vanilla_recipes.data
        counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        self.assertEqual(counts, {"shaped": 634, "shapeless": 253, "cooking": 112, "stonecutting": 250,
                                  "smithing_transform": 9, "smithing_trim": 18, "special": 14})
        kinds = {}
        for recipe in data["cooking"]:
            kinds[recipe["type"]] = kinds.get(recipe["type"], 0) + 1
        self.assertEqual(kinds, {"smelting": 70, "blasting": 24, "smoking": 9, "campfire_cooking": 9})

    def test_stonecutting_and_smithing_lookups(self):
        from world.crafting import vanilla_recipes
        results = {r["result"][0]: r["result"][1] for r in vanilla_recipes.stonecutting_recipes("minecraft:stone")}
        self.assertEqual(results["minecraft:stone_slab"], 2)
        self.assertIn("minecraft:stone_bricks", results)
        self.assertEqual(vanilla_recipes.stonecutting_recipes("minecraft:dirt"), [])
        netherite = [r for r in vanilla_recipes.smithing_transform if r["result"][0] == "minecraft:netherite_sword"]
        self.assertEqual(len(netherite), 1)
        self.assertEqual(netherite[0]["addition"], ["minecraft:netherite_ingot"])
        trim = vanilla_recipes.smithing_trim[0]
        self.assertIn("minecraft:diamond_chestplate", trim["base"])

    def test_furnace_recipe_types(self):
        from world.block_behavior import furnace_recipe
        self.assertEqual(furnace_recipe("furnace", "minecraft:raw_iron"), ("minecraft:iron_ingot", 0.7, 200))
        self.assertEqual(furnace_recipe("blast_furnace", "minecraft:raw_iron"), ("minecraft:iron_ingot", 0.7, 100))
        self.assertIsNone(furnace_recipe("blast_furnace", "minecraft:beef"))
        self.assertEqual(furnace_recipe("smoker", "minecraft:beef"), ("minecraft:cooked_beef", 0.35, 100))
        self.assertIsNone(furnace_recipe("smoker", "minecraft:raw_iron"))
        self.assertEqual(furnace_recipe("furnace", "minecraft:cactus")[0], "minecraft:green_dye")

    def test_blast_furnace_smelts_ore_in_100_ticks_and_refuses_food(self):
        from world.block_behavior import ContainerData, container_manager
        from world.inventory import ItemStack
        saved = dict(container_manager.containers)
        try:
            container_manager.containers.clear()
            furnace = ContainerData(type="blast_furnace")
            furnace.items[0] = ItemStack("minecraft:raw_gold", 2)
            furnace.items[1] = ItemStack("minecraft:coal", 1)
            container_manager.containers[(0, 64, 0)] = furnace
            for _ in range(99):
                container_manager.tick_furnaces(None)
            self.assertIsNone(furnace.items[2])
            container_manager.tick_furnaces(None)
            self.assertEqual((furnace.items[2].item_id, furnace.items[2].count), ("minecraft:gold_ingot", 1))
            food = ContainerData(type="blast_furnace")
            food.items[0] = ItemStack("minecraft:beef", 1)
            food.items[1] = ItemStack("minecraft:coal", 1)
            container_manager.containers[(1, 64, 0)] = food
            for _ in range(300):
                container_manager.tick_furnaces(None)
            self.assertIsNone(food.items[2])
            self.assertEqual(food.items[1].count, 1)          # no fuel burnt without a recipe
        finally:
            container_manager.containers.clear()
            container_manager.containers.update(saved)

    def test_campfire_recipes_come_from_the_data(self):
        from world.block_entity_behaviors import CAMPFIRE_RECIPES, campfire_recipe
        for item, result in CAMPFIRE_RECIPES.items():
            self.assertEqual(campfire_recipe(item), (result, 600))
        self.assertIsNone(campfire_recipe("minecraft:raw_iron"))


class _Reader:
    """Reads the Update Recipes layout back (see world/recipe_packets.py)."""

    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def varint(self) -> int:
        value = shift = 0
        while True:
            byte = self.data[self.pos]
            self.pos += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7

    def string(self) -> str:
        n = self.varint()
        self.pos += n
        return self.data[self.pos - n:self.pos].decode()

    def slot(self):
        count = self.varint()
        if count == 0:
            return None
        item = self.varint()
        added, removed = self.varint(), self.varint()
        assert added == 0 and removed == 0
        return item, count

    def ingredient(self) -> list:
        return [self.slot() for _ in range(self.varint())]

    def boolean(self) -> bool:
        self.pos += 1
        return self.data[self.pos - 1] != 0

    def f32(self) -> float:
        self.pos += 4
        return struct.unpack(">f", self.data[self.pos - 4:self.pos])[0]


class UpdateRecipesTests(unittest.TestCase):
    def test_payload_reads_back_whole(self):
        from world.recipe_packets import SERIALIZER_IDS, update_recipes_payload
        names = {v: k for k, v in SERIALIZER_IDS.items()}
        r = _Reader(update_recipes_payload())
        total = r.varint()
        seen = {}
        stone_slab = None
        for _ in range(total):
            rid = r.string()
            kind = names[r.varint()]
            seen[kind] = seen.get(kind, 0) + 1
            if kind == "crafting_shaped":
                r.string(), r.varint()
                width, height = r.varint(), r.varint()
                for _ in range(width * height):
                    r.ingredient()
                r.slot(), r.boolean()
            elif kind == "crafting_shapeless":
                r.string(), r.varint()
                for _ in range(r.varint()):
                    r.ingredient()
                r.slot()
            elif kind in ("smelting", "blasting", "smoking", "campfire_cooking"):
                r.string(), r.varint(), r.ingredient(), r.slot(), r.f32(), r.varint()
            elif kind == "stonecutting":
                r.string()
                ingredient, result = r.ingredient(), r.slot()
                if rid == "minecraft:stone_slab_from_stone_stonecutting":
                    stone_slab = (ingredient, result)
            elif kind == "smithing_transform":
                r.ingredient(), r.ingredient(), r.ingredient(), r.slot()
            elif kind == "smithing_trim":
                r.ingredient(), r.ingredient(), r.ingredient()
            else:
                r.varint()
        self.assertEqual(r.pos, len(r.data))
        self.assertEqual(total, 1290)
        self.assertEqual(seen["stonecutting"], 250)
        from world.inventory import item_name_to_protocol_id
        self.assertEqual(stone_slab, ([(item_name_to_protocol_id("minecraft:stone"), 1)],
                                      (item_name_to_protocol_id("minecraft:stone_slab"), 2)))

    def test_serializer_ids_follow_the_1_21_1_registry(self):
        from world.recipe_packets import SERIALIZER_IDS
        self.assertEqual(sorted(SERIALIZER_IDS.values()), list(range(23)))
        self.assertEqual(SERIALIZER_IDS["crafting_special_shielddecoration"], 11)
        self.assertEqual(SERIALIZER_IDS["stonecutting"], 19)

    def test_players_get_the_packet(self):
        from protocol.packet_map import get_clientbound_packet
        from world.recipe_packets import send_update_recipes
        sent = []

        class Conn:
            protocol_version = 767

            async def send_packet(self, pid, payload):
                sent.append((pid, len(payload)))

        asyncio.run(send_update_recipes(Conn()))
        self.assertEqual(sent[0][0], get_clientbound_packet(767, "declare_recipes"))
        self.assertGreater(sent[0][1], 50000)


if __name__ == "__main__":
    unittest.main()
