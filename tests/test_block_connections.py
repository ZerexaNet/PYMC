"""Fences, panes / iron bars, walls, fence gates and stairs connect like vanilla 1.21.1,
on both the Python reference engine and the native one (block audit 1b-2).

Placement goes through world.rs.blocks.connection_state (getStateForPlacement);
later neighbour changes through the engines' updateShape. isFaceSturdy comes from
world/data/face_sturdy.json (tools/gen_face_sturdy.py).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rs_harness import S, World  # noqa: E402

from world.rs.blocks import connection_state, is_face_sturdy  # noqa: E402
from world.rs.native import native_available  # noqa: E402

Y = 64


class FaceSturdyTests(unittest.TestCase):
    def test_full_and_partial_faces(self):
        self.assertTrue(all(is_face_sturdy(S("stone"), f) for f in ("down", "up", "north", "south", "west", "east")))
        for face in ("up", "east", "north"):
            self.assertFalse(is_face_sturdy(S("oak_fence"), face), face)
            self.assertFalse(is_face_sturdy(S("chest"), face), face)
            self.assertFalse(is_face_sturdy(S("hopper"), face), face)
        self.assertTrue(is_face_sturdy(S("stone_slab", type="bottom"), "down"))
        self.assertFalse(is_face_sturdy(S("stone_slab", type="bottom"), "up"))
        self.assertFalse(is_face_sturdy(S("stone_slab", type="bottom"), "east"))
        self.assertTrue(is_face_sturdy(S("stone_slab", type="top"), "up"))
        stairs = S("oak_stairs", facing="north", half="bottom", shape="straight")
        self.assertTrue(is_face_sturdy(stairs, "down"))
        self.assertTrue(is_face_sturdy(stairs, "north"))
        self.assertFalse(is_face_sturdy(stairs, "south"))
        # soul sand / mud: lowered collision box, full support shape
        self.assertTrue(is_face_sturdy(S("soul_sand"), "up"))
        self.assertTrue(is_face_sturdy(S("mud"), "east"))
        self.assertFalse(is_face_sturdy(0, "up"))

    def test_name_rules_match_the_block_tags(self):
        import json
        from protocol.gamedata import tags
        from world.rs import blocks as rb
        blocks = json.loads((Path(__file__).resolve().parent.parent / "world" / "blocks.json").read_text())
        by_id = {b["id"]: b["name"] for b in blocks}
        block_tags = tags()["minecraft:block"]
        checks = {"walls": rb.is_wall, "fences": rb.is_fence, "wall_post_override": rb.is_wall_post_override}
        for tag, rule in checks.items():
            tagged = {by_id[i] for i in block_tags["minecraft:" + tag]}
            ruled = {b["name"] for b in blocks if rule(S(b["name"]))}
            self.assertEqual(ruled, tagged, tag)


class ConnectionTests(unittest.TestCase):
    native = False

    def setUp(self):
        if self.native and not native_available():
            self.skipTest("native engine not built")
        self.w = World(native=self.native)

    def place(self, x, z, name, y=Y, **props):
        """BlockItem.place: getStateForPlacement, then setBlock with neighbour shape updates."""
        state = connection_state(S(name, **props), (x, y, z), lambda p: self.w.get(*p))
        self.w.set(x, y, z, state)
        return self.w.props(x, y, z)

    def at(self, x, z, y=Y):
        return self.w.props(x, y, z)

    # ---- fences
    def test_fence_connects_to_full_blocks_and_fences(self):
        self.w.set(1, Y, 0, S("stone"))
        p = self.place(0, 0, "oak_fence")
        self.assertEqual((p["east"], p["west"], p["north"], p["south"]), ("true", "false", "false", "false"))
        self.place(-1, 0, "spruce_fence")        # wooden fences join each other
        self.assertEqual(self.at(0, 0)["west"], "true")
        self.assertEqual(self.at(-1, 0)["east"], "true")

    def test_fence_disconnects_when_the_neighbour_goes(self):
        self.place(0, 0, "oak_fence")
        self.place(0, 1, "oak_fence")
        self.assertEqual(self.at(0, 0)["south"], "true")
        self.w.set(0, Y, 1, 0)
        self.assertEqual(self.at(0, 0)["south"], "false")

    def test_fence_ignores_exceptions_partial_faces_and_other_kinds(self):
        for name in ("oak_leaves", "pumpkin", "melon", "chest", "glass_pane", "nether_brick_fence", "shulker_box"):
            self.w = World(native=self.native)
            self.w.set(1, Y, 0, S(name))
            self.assertEqual(self.place(0, 0, "oak_fence")["east"], "false", name)

    def test_fence_connects_to_a_gate_across_it_only(self):
        self.w.set(1, Y, 0, S("oak_fence_gate", facing="north"))
        self.assertEqual(self.place(0, 0, "oak_fence")["east"], "true")
        self.w.set(0, Y, 1, S("oak_fence_gate", facing="north"))
        self.assertEqual(self.at(0, 0)["south"], "false")

    # ---- panes and bars
    def test_panes_bars_and_walls_join(self):
        self.place(0, 0, "glass_pane")
        self.place(1, 0, "iron_bars")
        self.place(-1, 0, "cobblestone_wall")
        p = self.at(0, 0)
        self.assertEqual((p["east"], p["west"]), ("true", "true"))
        self.assertEqual(self.at(1, 0)["west"], "true")
        self.assertEqual(self.at(-1, 0)["east"], "low")
        self.place(0, 1, "red_stained_glass_pane")
        self.assertEqual(self.at(0, 0)["south"], "true")

    # ---- walls
    def test_lone_wall_is_a_post(self):
        p = self.place(0, 0, "cobblestone_wall")
        self.assertEqual((p["up"], p["north"], p["east"]), ("true", "none", "none"))

    def test_straight_wall_drops_its_post_and_goes_tall_under_a_block(self):
        self.place(0, -1, "cobblestone_wall")
        self.place(0, 1, "cobblestone_wall")
        p = self.place(0, 0, "cobblestone_wall")
        self.assertEqual((p["north"], p["south"], p["up"]), ("low", "low", "false"))
        self.w.set(0, Y + 1, 0, S("stone"))
        p = self.at(0, 0)
        self.assertEqual((p["north"], p["south"], p["up"]), ("tall", "tall", "false"))

    def test_torch_on_a_straight_wall_raises_the_post(self):
        self.place(1, 0, "cobblestone_wall")
        self.place(-1, 0, "cobblestone_wall")
        self.assertEqual(self.place(0, 0, "cobblestone_wall")["up"], "false")
        self.w.set(0, Y + 1, 0, S("torch"))
        self.assertEqual(self.at(0, 0)["up"], "true")

    def test_wall_corner_keeps_its_post(self):
        self.place(1, 0, "stone_brick_wall")
        self.place(0, 1, "stone_brick_wall")
        p = self.place(0, 0, "stone_brick_wall")
        self.assertEqual((p["east"], p["south"], p["up"]), ("low", "low", "true"))

    def test_fence_gate_between_walls_sits_in_wall(self):
        self.place(-1, 0, "cobblestone_wall")
        self.place(1, 0, "cobblestone_wall")
        self.assertEqual(self.place(0, 0, "oak_fence_gate", facing="north")["in_wall"], "true")
        self.w.set(1, Y, 0, 0)
        self.w.set(-1, Y, 0, 0)
        self.assertEqual(self.at(0, 0)["in_wall"], "false")

    # ---- stairs
    def test_stairs_corners(self):
        self.place(0, -1, "oak_stairs", facing="east", half="bottom")
        self.assertEqual(self.place(0, 0, "oak_stairs", facing="north", half="bottom")["shape"], "outer_right")
        self.place(0, 1, "oak_stairs", facing="east", half="bottom")
        # the stair in front (south) now gives an inner corner, the one behind an outer one: behind wins
        self.assertEqual(self.at(0, 0)["shape"], "outer_right")
        self.w.set(0, Y, -1, 0)
        self.assertEqual(self.at(0, 0)["shape"], "inner_right")
        self.w.set(0, Y, 1, 0)
        self.assertEqual(self.at(0, 0)["shape"], "straight")

    def test_stairs_of_another_half_do_not_join(self):
        self.place(0, -1, "oak_stairs", facing="west", half="top")
        self.assertEqual(self.place(0, 0, "oak_stairs", facing="north", half="bottom")["shape"], "straight")
        self.place(0, 1, "oak_stairs", facing="west", half="bottom")
        self.assertEqual(self.at(0, 0)["shape"], "inner_left")

    # ---- isFaceSturdy in the redstone engine
    def test_lever_falls_off_a_fence_side(self):
        self.w.set(1, Y, 0, S("stone"))
        self.w.set(0, Y, 0, S("lever", face="wall", facing="west"))
        self.assertEqual(self.w.name(0, Y, 0), "lever")
        self.w.set(1, Y, 0, S("oak_fence"))
        self.assertEqual(self.w.name(0, Y, 0), "air")


class NativeConnectionTests(ConnectionTests):
    native = True


if __name__ == "__main__":
    unittest.main()
