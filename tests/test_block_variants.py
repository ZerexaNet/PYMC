"""Door, trapdoor, fence gate and sign variants (block audit 1d): every variant is
registered, iron ones cannot be opened by hand, each block set type plays its own
sound, fence gates swing away from the player, and the sign editor uses the 1.21.1
open_sign_entity packet."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


class VariantTests(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, _ = self.a.world()
        self.sounds = []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append(sound)

        self.server.play_sound = play_sound

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def use(self, pos, yaw=0.0, item=None):
        import handlers.play.blocks as hb
        conn = self.a.conn(item, yaw=yaw)
        self.a.run(hb._use_item_on(conn, self.server, 0, *pos, 1, (0.5, 1.0, 0.5)))
        return conn

    def props(self, pos):
        return self.a.props_of(self.a.get(self.server, *pos))

    def test_every_variant_has_a_behavior(self):
        import json
        from world.block_behavior import (DoorBehavior, FenceGateBehavior, SignBehavior, TrapdoorBehavior,
                                          get_block_behavior)
        kinds = (("_trapdoor", TrapdoorBehavior), ("_door", DoorBehavior),
                 ("_fence_gate", FenceGateBehavior), ("_sign", SignBehavior))
        for block in json.loads((ROOT / "world" / "blocks.json").read_text()):
            for suffix, cls in kinds:
                if block["name"].endswith(suffix):
                    self.assertIsInstance(get_block_behavior("minecraft:" + block["name"]), cls, block["name"])
                    break

    def test_doors_toggle_with_their_set_type_sound(self):
        cases = {"oak_door": "wooden_door", "cherry_door": "cherry_wood_door", "bamboo_door": "bamboo_wood_door",
                 "crimson_door": "nether_wood_door", "copper_door": "copper_door",
                 "waxed_oxidized_copper_door": "copper_door"}
        for name, sound in cases.items():
            self.sounds.clear()
            self.a.put(self.server, 0, 64, 0, self.a.S(name, half="lower", facing="north"))
            self.a.put(self.server, 0, 65, 0, self.a.S(name, half="upper", facing="north"))
            self.use((0, 64, 0))
            self.assertEqual((self.props((0, 64, 0))["open"], self.props((0, 65, 0))["open"]), ("true", "true"), name)
            self.use((0, 64, 0))
            self.assertEqual(self.props((0, 64, 0))["open"], "false", name)
            self.assertEqual(self.sounds, [f"minecraft:block.{sound}.open", f"minecraft:block.{sound}.close"], name)

    def test_trapdoors_toggle_with_their_sound(self):
        for name, sound in {"cherry_trapdoor": "cherry_wood_trapdoor", "exposed_copper_trapdoor": "copper_trapdoor",
                            "oak_trapdoor": "wooden_trapdoor"}.items():
            self.sounds.clear()
            self.a.put(self.server, 0, 64, 0, self.a.S(name))
            self.use((0, 64, 0))
            self.assertEqual(self.props((0, 64, 0))["open"], "true", name)
            self.assertEqual(self.sounds, [f"minecraft:block.{sound}.open"], name)

    def test_iron_doors_do_not_open_by_hand(self):
        self.a.put(self.server, 0, 64, 0, self.a.S("iron_door", half="lower", facing="north"))
        self.a.put(self.server, 0, 65, 0, self.a.S("iron_door", half="upper", facing="north"))
        self.use((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))["open"], "false")
        self.a.put(self.server, 0, 64, 0, self.a.S("iron_trapdoor"))
        self.use((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))["open"], "false")
        self.assertEqual(self.sounds, [])

    def test_fence_gate_swings_away_from_the_player(self):
        # the player looks south (yaw 0) at a gate facing north: it turns to face south
        self.a.put(self.server, 0, 64, 0, self.a.S("cherry_fence_gate", facing="north"))
        self.use((0, 64, 0), yaw=0.0)
        self.assertEqual((self.props((0, 64, 0))["open"], self.props((0, 64, 0))["facing"]), ("true", "south"))
        self.use((0, 64, 0), yaw=0.0)
        self.assertEqual((self.props((0, 64, 0))["open"], self.props((0, 64, 0))["facing"]), ("false", "south"))
        self.a.put(self.server, 0, 64, 0, self.a.S("oak_fence_gate", facing="east"))
        self.use((0, 64, 0), yaw=0.0)
        self.assertEqual(self.props((0, 64, 0))["facing"], "east")
        self.assertEqual(self.sounds, ["minecraft:block.cherry_wood_fence_gate.open",
                                       "minecraft:block.cherry_wood_fence_gate.close",
                                       "minecraft:block.fence_gate.open"])

    def test_sign_editor_uses_open_sign_entity(self):
        from protocol.packet_map import get_clientbound_packet
        for name in ("cherry_sign", "oak_hanging_sign", "bamboo_wall_hanging_sign"):
            self.a.put(self.server, 0, 64, 0, self.a.S(name))
            conn = self.use((0, 64, 0))
            self.assertEqual(conn.sent, [get_clientbound_packet(767, "open_sign_entity")], name)
        self.assertEqual(get_clientbound_packet(767, "open_sign_entity"), 0x34)


if __name__ == "__main__":
    unittest.main()
