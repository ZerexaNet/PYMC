"""Campfires and beacons (block audit 1e-3): campfire cooking, the beacon menu, Set Beacon and
the every-80-ticks beacon powers."""

import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


class _Base(unittest.TestCase):
    def setUp(self):
        from world.block_behavior import container_manager
        from world.block_entities import reset_index
        import world.block_entity_behaviors as beb
        self._saved = dict(container_manager.containers)
        container_manager.containers.clear()
        reset_index()
        beb._TICKS[0] = 0
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds = []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append(sound)

        self.server.play_sound = play_sound
        self.players = []
        self.server.get_online_players = lambda: list(self.players)

    def tearDown(self):
        from world.block_behavior import container_manager
        from world.block_entities import reset_index
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)
        reset_index()

    def conn(self, item=None, count=64, gamemode="survival", pos=(0.5, 64.0, -2.5)):
        from world.inventory import ItemStack
        conn = self.a.conn(None, gamemode=gamemode, pos=pos)
        conn.uuid = uuid.uuid4()
        conn.loaded_chunks = {(0, 0)}
        conn.tracked_entities = set()
        if item:
            conn.inventory_obj.set_slot(0, ItemStack(item, count))
        self.players.append(conn)
        return conn

    def use(self, conn, pos=P, face=2, cursor=(0.5, 0.5, 0.0)):
        import handlers.play.blocks as hb
        conn.sent.clear()
        self.a.run(hb._use_item_on(conn, self.server, 0, *pos, face, cursor))
        return conn

    def put(self, pos, name, **props):
        self.a.put(self.server, *pos, self.a.S(name, **props))

    def held(self, conn, slot=0):
        stack = conn.inventory_obj.get_slot(slot)
        return None if stack is None else (stack.item_id.split(":")[1], stack.count)

    def entity(self, pos=P):
        from world.block_behavior import container_manager
        return container_manager.get_container(*pos)

    def tick(self, n=1):
        from world.block_entity_behaviors import tick_block_entities
        for _ in range(n):
            self.a.run(tick_block_entities(self.server))


class CampfireTests(_Base):
    def test_food_goes_on_the_fire_and_cooks_in_600_ticks(self):
        from world.block_entities import client_nbt
        self.put(P, "campfire", lit="true")
        conn = self.conn("minecraft:beef", 2)
        self.use(conn)
        self.use(conn)
        fire = self.entity()
        self.assertEqual([s.item_id if s else None for s in fire.items],
                         ["minecraft:beef", "minecraft:beef", None, None])
        self.assertIsNone(self.held(conn))
        nbt = client_nbt(fire)
        self.assertEqual([(i["id"], int(i["count"]), i["Slot"].value) for i in nbt["Items"]],
                         [("minecraft:beef", 1, 0), ("minecraft:beef", 1, 1)])
        self.tick(599)
        self.assertEqual(self.entities, [])
        self.tick(1)
        self.assertEqual(sorted(e.item_name for e in self.entities), ["minecraft:cooked_beef"] * 2)
        self.assertTrue(all(e.vy == 0.2 for e in self.entities))
        self.assertEqual(fire.items, [None] * 4)

    def test_items_without_a_recipe_pass_and_a_full_fire_consumes(self):
        self.put(P, "soul_campfire", lit="true")
        stick = self.conn("minecraft:stick", 5)
        self.use(stick)
        self.assertEqual(self.held(stick), ("stick", 5))
        self.assertTrue(all(s is None for s in self.entity().items))
        kelp = self.conn("minecraft:kelp", 6)
        for _ in range(5):
            self.use(kelp)
        self.assertEqual(self.held(kelp), ("kelp", 2))       # four slots, the fifth try does nothing
        creative = self.conn("minecraft:potato", 1, gamemode="creative")
        self.entity().items[3] = None
        self.use(creative)
        self.assertEqual(self.held(creative), ("potato", 1))
        self.assertEqual(self.entity().items[3].item_id, "minecraft:potato")

    def test_an_unlit_fire_does_not_cook_and_cools_down(self):
        from world.block_entity_behaviors import _campfire_times
        self.put(P, "campfire", lit="true")
        self.use(self.conn("minecraft:cod", 1))
        self.tick(100)
        self.put(P, "campfire", lit="false")
        self.tick(10)
        times, _ = _campfire_times(self.entity())
        self.assertEqual(times[0], 80)
        self.tick(100)
        self.assertEqual(times[0], 0)
        self.assertEqual(self.entities, [])


class BeaconTests(_Base):
    def pyramid(self, levels, block="iron_block", pos=P):
        x, y, z = pos
        for layer in range(1, levels + 1):
            for bx in range(x - layer, x + layer + 1):
                for bz in range(z - layer, z + layer + 1):
                    self.put((bx, y - layer, bz), block)

    def beacon(self, levels=1):
        self.put(P, "beacon")
        self.pyramid(levels)
        for by in range(P[1] + 1, 320):
            self.put((0, by, 0), "air")

    def open(self, conn):
        from protocol.packet_map import get_clientbound_packet
        self.use(conn)
        self.assertIn(get_clientbound_packet(767, "open_screen"), conn.sent)
        return conn

    def set_beacon(self, conn, primary, secondary=None):
        from protocol.data_types import write_boolean, write_varint
        from world.beacon import handle_set_beacon
        from world.effects import EFFECTS
        payload = b""
        for effect in (primary, secondary):
            payload += write_boolean(effect is not None)
            if effect is not None:
                payload += write_varint(EFFECTS.index(effect))
        self.a.run(handle_set_beacon(conn, payload, self.server))

    def test_set_beacon_effect_is_in_the_767_packet_map(self):
        from protocol.packet_map import get_serverbound_packet
        self.assertEqual(get_serverbound_packet(767, "set_beacon_effect"), 0x2E)

    def test_payment_slot_holds_one_payment_item(self):
        from world.inventory import ItemStack
        from world.inventory_interactions import _click_basic, _click_shift
        self.beacon()
        conn = self.open(self.conn())
        inv = conn.inventory_obj
        inv.carried_item = ItemStack("minecraft:dirt", 3)
        _click_basic(conn, ("block", 0), 0)
        self.assertIsNone(self.entity().items[0])
        inv.carried_item = ItemStack("minecraft:iron_ingot", 5)
        _click_basic(conn, ("block", 0), 0)
        self.assertEqual(self.entity().items[0].count, 1)
        self.assertEqual(inv.carried_item.count, 4)
        self.entity().items[0] = None
        inv.carried_item = None
        inv.set_slot(9, ItemStack("minecraft:diamond", 7))
        _click_shift(conn, conn._open_window_id, ("player", 9))  # a stack: not the payment slot
        self.assertIsNone(self.entity().items[0])
        self.assertIsNone(inv.get_slot(9))
        self.assertEqual(self.held(conn), ("diamond", 7))   # main inventory -> hotbar
        inv.set_slot(10, ItemStack("minecraft:diamond", 1))
        _click_shift(conn, conn._open_window_id, ("player", 10))
        self.assertEqual(self.entity().items[0].count, 1)
        self.assertIsNone(inv.get_slot(10))

    def test_set_beacon_takes_the_payment_and_powers_reach_players(self):
        from world.effects import EFFECTS
        from world.inventory import ItemStack
        from handlers.play.effects import container_of
        self.beacon(levels=1)
        conn = self.open(self.conn())
        self.set_beacon(conn, "speed")
        self.assertIsNone(self.entity().extra.get("primary"))   # no payment: nothing happens
        self.entity().items[0] = ItemStack("minecraft:emerald", 1)
        self.set_beacon(conn, "speed", "regeneration")
        beacon = self.entity()
        self.assertEqual((beacon.extra["primary"], beacon.extra["secondary"]), ("speed", "regeneration"))
        self.assertIsNone(beacon.items[0])
        far = self.conn(pos=(30.5, 64.0, 0.5))                 # level 1 reaches 20 blocks
        self.tick(80)
        speed = container_of(conn).get("speed")
        self.assertIsNotNone(speed)
        self.assertEqual((speed.amplifier, speed.duration, speed.ambient), (0, 220, True))
        self.assertIsNone(container_of(conn).get("regeneration"))   # secondary needs level 4
        self.assertIsNone(container_of(far).get("speed"))
        self.assertIn("minecraft:block.beacon.activate", self.sounds)
        self.assertIn("minecraft:block.beacon.ambient", self.sounds)
        self.assertIn("speed", EFFECTS)

    def test_level_four_beacon_amplifies_and_adds_the_secondary(self):
        from world.inventory import ItemStack
        from handlers.play.effects import container_of
        self.beacon(levels=4)
        conn = self.open(self.conn())
        self.entity().items[0] = ItemStack("minecraft:netherite_ingot", 1)
        self.set_beacon(conn, "haste", "haste")
        self.tick(80)
        self.assertEqual(self.entity().extra["levels"], 4)
        self.assertEqual(container_of(conn).get("haste").amplifier, 1)
        self.assertEqual(container_of(conn).get("haste").duration, (9 + 8) * 20)
        self.entity().items[0] = ItemStack("minecraft:gold_ingot", 1)
        self.set_beacon(conn, "strength", "regeneration")
        self.tick(80)
        self.assertEqual(container_of(conn).get("strength").amplifier, 0)
        self.assertIsNotNone(container_of(conn).get("regeneration"))

    def test_invalid_effects_are_ignored(self):
        from world.inventory import ItemStack
        self.beacon()
        conn = self.open(self.conn())
        self.entity().items[0] = ItemStack("minecraft:emerald", 1)
        self.set_beacon(conn, "wither")
        self.assertIsNone(self.entity().extra.get("primary"))

    def test_beam_and_pyramid(self):
        from world.beacon import beam_clear, pyramid_levels
        self.beacon(levels=2)
        self.assertEqual(pyramid_levels(self.server, *P), 2)
        self.assertTrue(beam_clear(self.server, *P))
        self.put((0, 70, 0), "glass")
        self.assertTrue(beam_clear(self.server, *P))
        self.put((0, 70, 0), "bedrock")
        self.assertTrue(beam_clear(self.server, *P))
        self.put((0, 70, 0), "stone")
        self.assertFalse(beam_clear(self.server, *P))
        self.put((1, 63, 1), "dirt")
        self.assertEqual(pyramid_levels(self.server, *P), 0)

    def test_losing_the_pyramid_deactivates(self):
        self.beacon(levels=1)
        self.open(self.conn())
        self.tick(80)
        self.assertEqual(self.entity().extra["levels"], 1)
        self.put((0, 63, 0), "dirt")
        self.sounds.clear()
        self.tick(80)
        self.assertEqual(self.entity().extra["levels"], 0)
        self.assertEqual(self.sounds, ["minecraft:block.beacon.deactivate"])

    def test_closing_the_menu_gives_the_payment_back(self):
        from world.beacon import return_payment
        from world.inventory import ItemStack
        self.beacon()
        conn = self.open(self.conn())
        self.entity().items[0] = ItemStack("minecraft:iron_ingot", 1)
        self.assertEqual(return_payment(conn), [])
        self.assertIsNone(self.entity().items[0])
        self.assertEqual(self.held(conn), ("iron_ingot", 1))


if __name__ == "__main__":
    unittest.main()
