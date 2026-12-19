"""Simple state-only block interactions (block audit 1e-1): flower pots, candle cakes,
pumpkin carving, berries, beehives, cauldrons, respawn anchors, the dragon egg, bells
and end portal frames."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


class SimpleInteractionTests(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.actions = [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append(sound)

        async def block_action(pos, block, event, param):
            self.actions.append((pos, block, event, param))

        self.server.play_sound = play_sound
        self.server._send_block_action = block_action

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def use(self, item=None, count=64, face=1, cursor=(0.5, 1.0, 0.5), gamemode="survival", yaw=0.0, nbt=None,
            conn=None):
        import handlers.play.blocks as hb
        from world.inventory import ItemStack
        if conn is None:
            conn = self.a.conn(None, yaw=yaw, gamemode=gamemode)
            if item:
                conn.inventory_obj.set_slot(0, ItemStack(item, count, nbt=nbt))
        self.a.run(hb._use_item_on(conn, self.server, 0, *P, face, cursor))
        return conn

    def put(self, name, **props):
        self.a.put(self.server, *P, self.a.S(name, **props))

    def block(self, pos=P):
        state = self.a.get(self.server, *pos)
        return self.a.name_of(state).split(":")[1], self.a.props_of(state)

    def held(self, conn):
        stack = conn.inventory_obj.get_slot(0)
        return None if stack is None else (stack.item_id.split(":")[1], stack.count)

    def drops(self):
        return sorted((e.item_name.split(":")[1], e.count) for e in self.entities)

    # ------------------------------------------------------------ flower pots
    def test_flower_pot_takes_and_gives_back_plants(self):
        self.put("flower_pot")
        conn = self.use("minecraft:poppy", 3)
        self.assertEqual(self.block()[0], "potted_poppy")
        self.assertEqual(self.held(conn), ("poppy", 2))
        conn = self.use("minecraft:dandelion", 3)          # a full pot takes nothing
        self.assertEqual((self.block()[0], self.held(conn)), ("potted_poppy", ("dandelion", 3)))
        conn = self.use()                                   # empty hand takes the plant back
        self.assertEqual((self.block()[0], self.held(conn)), ("flower_pot", ("poppy", 1)))
        self.put("flower_pot")
        self.use("minecraft:azalea", 1)
        self.assertEqual(self.block()[0], "potted_azalea_bush")
        self.assertEqual(self.held(self.use()), ("azalea", 1))

    def test_every_potted_plant_is_an_item(self):
        from world.simple_interactions import _pot_contents
        pots = _pot_contents()
        self.assertEqual(len(pots), 34)
        for plant in pots:
            self.assertIn(plant, self.a.items, plant)

    # ------------------------------------------------------------ candle cakes
    def test_candle_cake_extinguish_then_eat(self):
        self.put("red_candle_cake", lit="true")
        self.use(cursor=(0.5, 0.9, 0.5))                    # empty hand on the candle: put out
        self.assertEqual(self.block(), ("red_candle_cake", {"lit": "false"}))
        self.assertEqual(self.sounds, ["minecraft:block.candle.extinguish"])
        conn = self.use(cursor=(0.5, 0.4, 0.5))             # on the cake: eaten, candle drops
        self.assertEqual(self.block(), ("cake", {"bites": "1"}))
        self.assertEqual(self.drops(), [("red_candle", 1)])
        self.assertEqual(conn.food, 12)

    def test_candle_cake_full_player_cannot_eat(self):
        self.put("candle_cake", lit="false")
        conn = self.a.conn(None)
        conn.food = 20
        self.use(conn=conn, cursor=(0.5, 0.4, 0.5))
        self.assertEqual(self.block()[0], "candle_cake")

    # ------------------------------------------------------------ pumpkin
    def test_shears_carve_a_pumpkin(self):
        self.put("pumpkin")
        conn = self.use("minecraft:shears", 1, face=3)       # clicked the south side
        self.assertEqual(self.block(), ("carved_pumpkin", {"facing": "south"}))
        self.assertEqual(self.drops(), [("pumpkin_seeds", 4)])
        self.assertEqual(conn.inventory_obj.get_slot(0).damage, 1)
        self.put("pumpkin")
        self.use("minecraft:shears", 1, face=1, yaw=0.0)      # from the top: faces the player (north)
        self.assertEqual(self.block()[1]["facing"], "north")

    # ------------------------------------------------------------ berries
    def test_sweet_berry_bush_picking(self):
        self.put("sweet_berry_bush", age="3")
        self.use()
        self.assertEqual(self.block()[1]["age"], "1")
        (name, count), = self.drops()
        self.assertEqual(name, "sweet_berries")
        self.assertIn(count, (2, 3))
        self.use()                                          # age 1: nothing to pick
        self.assertEqual(len(self.entities), 1)

    def test_cave_vines_drop_glow_berries(self):
        self.put("cave_vines_plant", berries="true")
        self.use()
        self.assertEqual(self.block()[1]["berries"], "false")
        self.assertEqual(self.drops(), [("glow_berries", 1)])

    # ------------------------------------------------------------ beehives
    def test_beehive_shears_and_bottle(self):
        self.put("beehive", honey_level="5")
        self.use("minecraft:shears", 1)
        self.assertEqual(self.block()[1]["honey_level"], "0")
        self.assertEqual(self.drops(), [("honeycomb", 3)])
        self.put("bee_nest", honey_level="5")
        conn = self.use("minecraft:glass_bottle", 1)
        self.assertEqual(self.held(conn), ("honey_bottle", 1))
        self.assertEqual(self.block()[1]["honey_level"], "0")
        self.put("beehive", honey_level="4")
        conn = self.use("minecraft:glass_bottle", 1)
        self.assertEqual(self.held(conn), ("glass_bottle", 1))

    # ------------------------------------------------------------ cauldrons
    def test_cauldron_buckets(self):
        self.put("cauldron")
        conn = self.use("minecraft:water_bucket", 1)
        self.assertEqual(self.block(), ("water_cauldron", {"level": "3"}))
        self.assertEqual(self.held(conn), ("bucket", 1))
        conn = self.use("minecraft:bucket", 1)
        self.assertEqual(self.block()[0], "cauldron")
        self.assertEqual(self.held(conn), ("water_bucket", 1))
        self.use("minecraft:lava_bucket", 1)
        self.assertEqual(self.block()[0], "lava_cauldron")
        self.use("minecraft:powder_snow_bucket", 1)         # a full bucket replaces any contents
        self.assertEqual(self.block(), ("powder_snow_cauldron", {"level": "3"}))

    def test_cauldron_bottles(self):
        self.put("water_cauldron", level="2")
        conn = self.use("minecraft:glass_bottle", 2)
        self.assertEqual(self.block(), ("water_cauldron", {"level": "1"}))
        potion = conn.inventory_obj.get_slot(0)
        self.assertEqual(self.held(conn), ("glass_bottle", 1))
        bottles = [s for s in conn.inventory_obj.slots if s is not None and s.item_id == "minecraft:potion"]
        self.assertEqual([b.nbt for b in bottles], [{"potion": "water"}])
        self.assertIsNotNone(potion)
        self.use("minecraft:glass_bottle", 1)
        self.assertEqual(self.block()[0], "cauldron")
        conn = self.use("minecraft:potion", 1, nbt={"potion": "water"})
        self.assertEqual(self.block(), ("water_cauldron", {"level": "1"}))
        self.assertEqual(self.held(conn), ("glass_bottle", 1))
        self.use("minecraft:potion", 1, nbt={"potion": "healing"})   # only water
        self.assertEqual(self.block(), ("water_cauldron", {"level": "1"}))
        self.put("water_cauldron", level="2")
        self.use("minecraft:bucket", 1)                       # not full: no water bucket
        self.assertEqual(self.block(), ("water_cauldron", {"level": "2"}))

    def test_cauldron_creative_keeps_items(self):
        self.put("cauldron")
        conn = self.use("minecraft:water_bucket", 1, gamemode="creative")
        self.assertEqual(self.held(conn), ("water_bucket", 1))
        self.assertEqual(self.block()[0], "water_cauldron")

    # ------------------------------------------------------------ respawn anchor
    def test_respawn_anchor_charges_with_glowstone(self):
        self.put("respawn_anchor", charges="3")
        conn = self.use("minecraft:glowstone", 2)
        self.assertEqual(self.block()[1]["charges"], "4")
        self.assertEqual(self.held(conn), ("glowstone", 1))
        self.use("minecraft:glowstone", 2)
        self.assertEqual(self.block()[1]["charges"], "4")

    # ------------------------------------------------------------ dragon egg
    def test_dragon_egg_teleports(self):
        import random
        random.seed(1)                                      # the world is air apart from the y=63 stone floor
        self.put("dragon_egg")
        self.use()
        self.assertEqual(self.block()[0], "air")
        found = [(x, y, z) for x in range(-15, 16) for y in range(57, 72) for z in range(-15, 16)
                 if self.block((x, y, z))[0] == "dragon_egg"]
        self.assertEqual(len(found), 1, found)
        x, y, z = found[0]
        self.assertTrue(abs(x) <= 15 and abs(y - 64) <= 7 and abs(z) <= 15 and y != 63)

    def test_dragon_egg_stays_without_room(self):
        for dy in range(-7, 8):
            for dx in range(-15, 16):
                for dz in range(-15, 16):
                    self.a.put(self.server, dx, 64 + dy, dz, self.a.S("stone"))
        self.put("dragon_egg")
        self.use()
        self.assertEqual(self.block()[0], "dragon_egg")

    # ------------------------------------------------------------ bell
    def test_bell_rings_on_proper_sides(self):
        self.put("bell", attachment="floor", facing="north")
        self.use(face=2, cursor=(0.5, 0.5, 0.0))            # north side, along its facing axis
        self.assertEqual(self.actions, [(P, "minecraft:bell", 1, 2)])
        self.assertEqual(self.sounds, ["minecraft:block.bell.use"])
        self.use(face=4, cursor=(0.0, 0.5, 0.5))            # west side of a floor bell facing north: no
        self.use(face=2, cursor=(0.5, 0.9, 0.0))            # too high
        self.use(face=1)                                    # top
        self.assertEqual(len(self.actions), 1)
        self.put("bell", attachment="single_wall", facing="north")
        self.use(face=5, cursor=(1.0, 0.5, 0.5))
        self.assertEqual(self.actions[-1], (P, "minecraft:bell", 1, 5))

    # ------------------------------------------------------------ end portal frame
    def test_end_portal_frame_takes_an_eye(self):
        self.put("end_portal_frame", facing="north", eye="false")
        conn = self.use("minecraft:ender_eye", 2)
        self.assertEqual(self.block()[1]["eye"], "true")
        self.assertEqual(self.held(conn), ("ender_eye", 1))
        conn = self.use("minecraft:ender_eye", 2)
        self.assertEqual(self.held(conn), ("ender_eye", 2))


if __name__ == "__main__":
    unittest.main()
