"""
Placement states found by the block audit (tools/block_audit.py, batch 1b):
wall variants, banner rotation, hanging signs, lanterns, crafter
orientation, two-block plants, plant placement conditions (vanilla
mayPlaceOn with the block tags), lily pads and frogspawn on water.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def side(self, item, face=2, yaw=0.0, pitch=0.0):
        """Click the side ``face`` of a stone block at (0, 64, 0)."""
        offsets = {2: ((0.5, 0.5, 0.0)), 3: (0.5, 0.5, 1.0), 4: (0.0, 0.5, 0.5), 5: (1.0, 0.5, 0.5)}
        _, pos, state = self.a.place(item, None, face, yaw, pitch, target=(0, 64, 0),
                                     env={(0, 64, 0): self.a.stone}, cursor=offsets[face])
        return self.a.name_of(state).split(":")[-1], self.a.props_of(state)

    def top(self, item, support=None, yaw=0.0, pitch=30.0, env=None):
        _, pos, state = self.a.place(item, support, 1, yaw, pitch, env=env)
        return self.a.name_of(state).split(":")[-1], self.a.props_of(state)

    def under(self, item, yaw=0.0, pitch=-60.0, sneaking=False, above=None):
        """Click the bottom face of a block at (0, 66, 0)."""
        _, pos, state = self.a.place(item, None, 0, yaw, pitch, target=(0, 66, 0),
                                     env={(0, 66, 0): above or self.a.stone}, cursor=(0.5, 0.0, 0.5))
        return self.a.name_of(state).split(":")[-1], self.a.props_of(state)

    def test_wall_variants_go_on_the_wall_facing_away(self):
        for item, wall in (("white_banner", "white_wall_banner"), ("zombie_head", "zombie_wall_head"),
                           ("skeleton_skull", "skeleton_wall_skull"), ("tube_coral_fan", "tube_coral_wall_fan"),
                           ("torch", "wall_torch")):
            for face, facing in ((2, "north"), (3, "south"), (4, "west"), (5, "east")):
                name, props = self.side("minecraft:" + item, face)
                self.assertEqual((name, props.get("facing")), (wall, facing), (item, face))

    def test_banner_rotation_faces_the_player(self):
        for yaw, rotation in ((0.0, "8"), (90.0, "12"), (180.0, "0"), (270.0, "4")):
            name, props = self.top("minecraft:red_banner", yaw=yaw)
            self.assertEqual((name, props["rotation"]), ("red_banner", rotation), yaw)

    def test_hanging_sign_under_a_full_block_is_square_to_the_player(self):
        name, props = self.under("minecraft:oak_hanging_sign", yaw=0.0)
        self.assertEqual((name, props["attached"], props["rotation"]), ("oak_hanging_sign", "false", "8"))
        name, props = self.under("minecraft:oak_hanging_sign", yaw=100.0)      # looking west
        self.assertEqual(props["rotation"], "12")

    def test_hanging_sign_under_a_fence_uses_one_chain_and_16_rotations(self):
        name, props = self.under("minecraft:oak_hanging_sign", yaw=22.5, above=self.a.S("oak_fence"))
        self.assertEqual((props["attached"], props["rotation"]), ("true", "9"))

    def test_hanging_sign_on_a_wall_hangs_beside_the_clicked_block(self):
        # clicking the north side, looking south-east: facing is square to the clicked face
        name, props = self.side("minecraft:oak_hanging_sign", 2, yaw=-60.0)
        self.assertEqual(name, "oak_wall_hanging_sign")
        self.assertIn(props["facing"], ("east", "west"))
        name, props = self.side("minecraft:oak_hanging_sign", 5, yaw=150.0)
        self.assertIn(props["facing"], ("north", "south"))

    def test_hanging_sign_not_on_top_of_a_block(self):
        name, _ = self.top("minecraft:oak_hanging_sign")
        self.assertEqual(name, "air")

    def test_lantern_hangs_when_looking_up_at_a_ceiling(self):
        name, props = self.under("minecraft:lantern", pitch=-60.0)
        self.assertEqual((name, props["hanging"]), ("lantern", "true"))
        name, props = self.top("minecraft:lantern", pitch=60.0)
        self.assertEqual((name, props["hanging"]), ("lantern", "false"))

    def test_crafter_faces_the_player(self):
        self.assertEqual(self.top("minecraft:crafter", yaw=0.0, pitch=0.0)[1]["orientation"], "north_up")
        self.assertEqual(self.top("minecraft:crafter", yaw=90.0, pitch=0.0)[1]["orientation"], "east_up")
        self.assertEqual(self.top("minecraft:crafter", yaw=0.0, pitch=89.0)[1]["orientation"], "up_south")
        self.assertEqual(self.top("minecraft:crafter", yaw=0.0, pitch=-89.0)[1]["orientation"], "down_north")

    def test_two_block_plants_get_their_upper_half(self):
        for item, support in (("pitcher_plant", "grass_block"), ("small_dripleaf", "moss_block"),
                              ("sunflower", "dirt")):
            server, pos, state = self.a.place("minecraft:" + item, self.a.S(support))
            above = self.a.get(server, pos[0], pos[1] + 1, pos[2])
            self.assertEqual(self.a.props_of(above).get("half"), "upper", item)

    def test_plants_need_their_soil(self):
        stone = self.a.stone
        for item in ("poppy", "oak_sapling", "short_grass", "wheat_seeds", "nether_wart", "cactus", "sugar_cane",
                     "dead_bush", "crimson_fungus", "bamboo", "big_dripleaf", "small_dripleaf", "azalea",
                     "sweet_berries", "chorus_flower"):
            self.assertEqual(self.top("minecraft:" + item, stone)[0], "air", item)
        for item, soil in (("poppy", "grass_block"), ("poppy", "farmland"), ("oak_sapling", "moss_block"),
                           ("wheat_seeds", "farmland"), ("nether_wart", "soul_sand"), ("cactus", "red_sand"),
                           ("dead_bush", "terracotta"), ("crimson_fungus", "soul_soil"), ("bamboo", "gravel"),
                           ("big_dripleaf", "clay"), ("azalea", "clay"), ("wither_rose", "netherrack"),
                           ("chorus_flower", "end_stone")):
            name, _ = self.top("minecraft:" + item, self.a.S(soil))
            self.assertNotEqual(name, "air", (item, soil))

    def test_sugar_cane_needs_water_beside_its_soil(self):
        self.assertEqual(self.top("minecraft:sugar_cane", self.a.S("sand"))[0], "air")
        name, _ = self.top("minecraft:sugar_cane", self.a.S("sand"), env={(1, 63, 0): self.a.S("water")})
        self.assertEqual(name, "sugar_cane")

    def test_lily_pad_and_frogspawn_on_a_water_source(self):
        for item in ("lily_pad", "frogspawn"):
            _, _, state = self.a.place_on_water("minecraft:" + item)
            self.assertEqual(self.a.name_of(state), "minecraft:" + item)
            self.assertEqual(self.top("minecraft:" + item, self.a.stone)[0], "air", item)
        self.assertEqual(self.top("minecraft:lily_pad", self.a.S("ice"))[0], "lily_pad")

    def test_no_lily_pad_on_flowing_water(self):
        from handlers.play.effects import handle_use_item
        from world.placement import with_props
        server, _ = self.a.world()
        self.a.put(server, 0, 63, 0, with_props(self.a.S("water"), level=3))
        conn = self.a.conn("minecraft:lily_pad", pitch=46.0, pos=(0.5, 64.0, -1.5))
        self.a.run(handle_use_item(conn, b"", server))
        self.assertEqual(self.a.get(server, 0, 64, 0), 0)


if __name__ == "__main__":
    unittest.main()
