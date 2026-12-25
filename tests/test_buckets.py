"""Water, lava and empty buckets on the world (BucketItem), through the real packets."""

import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from protocol.data_types import write_position, write_varint  # noqa: E402
from tools.block_audit import Auditor  # noqa: E402
from world.fluids import FluidSystem  # noqa: E402

FLOOR = (0, 63, 0)
TOP = (0, 64, 0)


class BucketTests(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.effects = [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4, exclude=None):
            self.sounds.append((sound.split(":")[1], exclude))

        async def effect(kind, payload):
            self.effects.append((kind, payload))

        self.server.play_sound = play_sound
        self.server._redstone_effect = effect
        self.put(FLOOR, "stone")

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def put(self, pos, name, **props):
        self.a.put(self.server, *pos, self.a.S(name, **props))

    def block(self, pos):
        state = self.a.get(self.server, *pos)
        return self.a.name_of(state).split(":")[1], self.a.props_of(state)

    def player(self, item, count=1, gamemode="survival", slot=0, **kw):
        from world.inventory import ItemStack
        kw.setdefault("pos", (0.5, 64.0, -1.5))
        conn = self.a.conn(None, gamemode=gamemode, **kw)
        conn.inventory_obj.set_slot(slot, ItemStack("minecraft:" + item, count))
        return conn

    def click(self, conn, pos=None, face=1, cursor=(0.5, 1.0, 0.5), hand=0, sequence=7, skip=1):
        """What the client sends: Use Item On when it looks at a block, then Use Item."""
        import handlers.play.blocks as hb
        from handlers.play.effects import handle_use_item
        if pos is not None:
            self.a.run(hb._handle_block_place(
                conn, write_varint(hand) + write_position(*pos) + write_varint(face)
                + struct.pack(">fff", *cursor) + b"\0" + write_varint(sequence), self.server))
        payload = write_varint(hand) + write_varint(sequence + skip) + struct.pack(">ff", conn.yaw, conn.pitch)
        return self.a.run(handle_use_item(conn, payload, self.server))

    def held(self, conn, slot=0):
        stack = conn.inventory_obj.get_slot(slot)
        return None if stack is None else (stack.item_id.split(":")[1], stack.count)

    def test_pour_beside_the_clicked_face(self):
        for item, block, sound in (("water_bucket", "water", "item.bucket.empty"),
                                   ("lava_bucket", "lava", "item.bucket.empty_lava")):
            self.put(TOP, "air")
            conn = self.player(item)
            self.click(conn, FLOOR)
            self.assertEqual(self.block(TOP), (block, {"level": "0"}))
            self.assertEqual(self.held(conn), ("bucket", 1))
            self.assertEqual(self.sounds[-1], (sound, conn))        # the client plays its own

    def test_poured_water_flows(self):
        self.server.fluid_system = FluidSystem(self.server)
        for x in range(-2, 3):
            for z in range(-2, 3):
                self.put((x, 63, z), "stone")
        self.click(self.player("water_bucket"), FLOOR)
        self.assertTrue(self.server.fluid_system._scheduled)

    def test_the_change_is_acknowledged(self):
        import handlers.play.blocks as hb
        acknowledged = []

        async def acknowledge(conn, sequence):
            acknowledged.append(sequence)

        with mock.patch.object(hb, "_acknowledge_block_change", acknowledge):
            self.click(self.player("water_bucket"), FLOOR, sequence=20)
        self.assertEqual(acknowledged, [20, 21])

    def test_use_item_alone_pours_nothing(self):
        conn = self.player("water_bucket")
        self.click(conn)
        self.click(conn, FLOOR, skip=2)                             # another click's sequence number
        self.assertEqual((self.block(TOP)[0], self.held(conn)), ("air", ("water_bucket", 1)))

    def test_scoop_a_source_in_front_of_the_block(self):
        for block, item in (("water", "water_bucket"), ("lava", "lava_bucket")):
            for clicked in (FLOOR, None):
                self.put(TOP, block)
                conn = self.player("bucket", 3, pitch=50.0, pos=(0.5, 64.0, -0.8))
                self.click(conn, clicked)
                self.assertEqual(self.block(TOP)[0], "air", (block, clicked))
                self.assertEqual((self.held(conn), self.held(conn, 1)), (("bucket", 2), (item, 1)))

    def test_flowing_fluid_is_not_scooped(self):
        self.put(TOP, "water", level="2")
        conn = self.player("bucket", pitch=50.0, pos=(0.5, 64.0, -0.8))
        self.click(conn, FLOOR)
        self.assertEqual((self.block(TOP)[0], self.held(conn)), ("water", ("bucket", 1)))

    def test_a_source_behind_flowing_water_is_scooped(self):
        self.put(TOP, "water", level="0")
        self.put((0, 64, -1), "water", level="3")
        self.put((0, 63, -1), "stone")
        conn = self.player("bucket", pos=(0.5, 64.0, -2.5))
        conn.yaw, conn.pitch = 0.0, 22.1                         # through the flowing water at the source
        self.click(conn)
        self.assertEqual(self.held(conn), ("water_bucket", 1))
        self.assertEqual(self.block(TOP)[0], "air")
        self.assertEqual(self.block((0, 64, -1)), ("water", {"level": "3"}))

    def test_a_block_in_front_hides_the_source(self):
        self.put((0, 64, 0), "stone")
        self.put((0, 64, 1), "water")
        conn = self.player("bucket", pitch=40.0)
        self.click(conn, TOP, face=2, cursor=(0.5, 0.4, 0.0))
        self.assertEqual((self.block((0, 64, 1))[0], self.held(conn)), ("water", ("bucket", 1)))

    def test_waterlogged_blocks(self):
        self.put(TOP, "stone_slab", type="bottom", waterlogged="false")
        self.click(self.player("water_bucket"), TOP)
        self.assertEqual(self.block(TOP)[1]["waterlogged"], "true")
        self.assertEqual(self.block((0, 65, 0))[0], "air")
        conn = self.player("bucket")
        self.click(conn, TOP, cursor=(0.5, 0.5, 0.5))
        self.assertEqual((self.block(TOP)[1]["waterlogged"], self.held(conn)), ("false", ("water_bucket", 1)))
        self.click(self.player("lava_bucket"), TOP)                 # lava goes beside it
        self.assertEqual((self.block(TOP)[1]["waterlogged"], self.block((0, 65, 0))[0]), ("false", "lava"))

    def test_water_puts_out_campfires_and_candles(self):
        for name, sound in (("campfire", "entity.generic.extinguish_fire"), ("candle", "block.candle.extinguish")):
            self.put(TOP, name, lit="true", waterlogged="false")
            self.click(self.player("water_bucket"), TOP)
            props = self.block(TOP)[1]
            self.assertEqual((props["lit"], props["waterlogged"]), ("false", "true"), name)
            self.assertIn(sound, [s for s, _ in self.sounds])

    def test_plants_are_washed_away_and_drop(self):
        self.put(TOP, "poppy")
        self.click(self.player("water_bucket"), FLOOR)
        self.assertEqual(self.block(TOP)[0], "water")
        self.assertEqual([k for k, _ in self.effects], ["drop"])

    def test_a_solid_neighbour_takes_nothing(self):
        self.put(TOP, "stone")
        conn = self.player("lava_bucket")
        self.click(conn, FLOOR)
        self.assertEqual((self.block(TOP)[0], self.held(conn)), ("stone", ("lava_bucket", 1)))

    def test_creative_keeps_the_bucket(self):
        conn = self.player("water_bucket", gamemode="creative")
        self.click(conn, FLOOR)
        self.assertEqual((self.block(TOP)[0], self.held(conn)), ("water", ("water_bucket", 1)))
        conn = self.player("bucket", gamemode="creative", pitch=50.0, pos=(0.5, 64.0, -0.8))
        self.click(conn, FLOOR)
        self.assertEqual((self.block(TOP)[0], self.held(conn), self.held(conn, 1)),
                         ("air", ("bucket", 1), ("water_bucket", 1)))

    def test_adventure_and_spectator_cannot(self):
        for mode in ("adventure", "spectator"):
            conn = self.player("water_bucket", gamemode=mode)
            self.click(conn, FLOOR)
            self.assertEqual((self.block(TOP)[0], self.held(conn)), ("air", ("water_bucket", 1)), mode)

    def test_offhand(self):
        conn = self.player("water_bucket", slot=40)
        self.click(conn, FLOOR, hand=1)
        self.assertEqual((self.block(TOP)[0], self.held(conn, 40)), ("water", ("bucket", 1)))

    def test_a_full_inventory_drops_the_filled_bucket(self):
        from world.inventory import ItemStack
        conn = self.player("bucket", 2, pitch=50.0, pos=(0.5, 64.0, -0.8))
        for i in range(1, 36):
            conn.inventory_obj.set_slot(i, ItemStack("minecraft:stone", 64))
        self.put(TOP, "water")
        self.click(conn, FLOOR)
        self.assertEqual(self.held(conn), ("bucket", 1))
        self.assertEqual([(e.item_name, e.count) for e in self.entities], [("minecraft:water_bucket", 1)])

    def test_out_of_reach(self):
        conn = self.player("water_bucket", pos=(40.5, 64.0, 0.5))
        self.click(conn, FLOOR)
        self.assertEqual(self.block(TOP)[0], "air")


if __name__ == "__main__":
    unittest.main()
