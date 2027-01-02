"""Horses, donkeys, mules and riding (vanilla 1.21.1)."""

import random
import struct
import types
import unittest
import uuid
from unittest import mock

from protocol.data_types import write_varint
from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, horse, riding, spawning
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.snbt import number

MOVE_VEHICLE, OPEN_HORSE, PASSENGERS, SET_EQUIPMENT, CLOSE = 0x31, 0x23, 0x5F, 0x5B, 0x12


class Base(test_animals.Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(horse._rng, "randrange", lambda n: n - 1)     # nothing by chance
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch("handlers.play.chunks._schedule_chunk_stream_update")
        self.streamed = patch.start()
        self.addCleanup(patch.stop)

    def player(self, *args, **values):
        conn = super().player(*args, **values)
        conn.vehicle, conn.alive, conn.advancement_progress, conn.teleport_id = None, True, None, 0
        return conn

    def horse(self, kind="horse", owner=None, saddle=False, **values):
        mob = self.mob(kind, **values)
        mob.attributes.set_base("generic.max_health", 20.0)
        mob.set_health(20.0)
        if owner is not None:
            mob.tame, mob.owner = True, uuid.UUID(owner.uuid)
        if saddle:
            mob.saddlebags.items[0] = ItemStack("minecraft:saddle", 1)
            mob.worn = horse._worn(mob)
        return mob

    def tick(self, count=1):
        for _ in range(count):
            super().tick()
            self.a.run(riding.tick(self.server))

    def packets(self, conn, pid):
        return [payload for sent, payload in conn.sent if sent == pid]

    def steer(self, conn, x, y, z, yaw=0.0):
        self.a.run(riding.handle_move_vehicle(conn, struct.pack(">dddff", x, y, z, yaw, 0.0), self.server))

    def action(self, conn, action, value=0):
        from handlers.play import _handle_entity_action
        self.a.run(_handle_entity_action(conn, write_varint(conn.entity_id) + write_varint(action)
                                         + write_varint(value), self.server))


class Riding(Base):
    def test_getting_on_and_off(self):
        conn = self.player()
        mob = self.horse(owner=conn)
        self.click(conn, mob)
        self.assertIs(conn.vehicle, mob)
        self.assertEqual(self.packets(conn, PASSENGERS)[-1],
                         write_varint(mob.entity_id) + b"\x01" + write_varint(conn.entity_id))
        self.assertAlmostEqual(conn.y, 64.84375)
        other = self.player()
        self.click(other, mob)                                  # only one fits
        self.assertIsNone(other.vehicle)
        from handlers.play import _handle_steer_vehicle
        self.a.run(_handle_steer_vehicle(conn, struct.pack(">ffB", 0.0, 0.0, 2), self.server))
        self.assertEqual((conn.vehicle, mob.passenger), (None, None))
        self.assertEqual(self.packets(conn, PASSENGERS)[-1], write_varint(mob.entity_id) + b"\x00")
        self.assertAlmostEqual(conn.x, mob.x - (1.3964844 + 0.6) / 2, places=4)         # its right side
        self.assertEqual(conn.y, 64.0)

    def test_who_sneaks_does_not_get_on(self):
        conn = self.player()
        conn.sneaking = True
        mob = self.horse()
        self.click(conn, mob)
        self.assertIsNone(conn.vehicle)

    def test_a_wall_sends_the_rider_to_the_other_side(self):
        conn = self.player()
        mob = self.horse(owner=conn, x=2.5)
        solid = self.server.get_block_at
        with mock.patch.object(self.server, "get_block_at", lambda x, y, z: 1 if x == 1 and y < 70 else solid(x, y, z)):
            x, y, _ = riding.dismount_place(mob, conn, self.server)
        self.assertGreater(x, mob.x)
        self.assertEqual(y, 64.0)

    def test_an_untamed_horse_throws_the_rider_off_until_it_gives_in(self):
        conn = self.player()
        mob = self.horse()
        self.click(conn, mob)
        rolls = {25: 0, 100: 99}
        with mock.patch.object(horse._rng, "randrange", lambda n: rolls.get(n, n - 1)):
            self.tick(2)
        self.assertEqual((conn.vehicle, mob.temper, mob.tame, bool(mob.rearing)), (None, 5, False, True))
        mob.rearing = 0
        self.click(conn, mob)
        rolls[100] = 4
        with mock.patch.object(horse._rng, "randrange", lambda n: rolls.get(n, n - 1)):
            self.tick(2)
        self.assertEqual((conn.vehicle, mob.tame, mob.owner), (mob, True, uuid.UUID(conn.uuid)))

    def test_the_client_steers_a_saddled_horse(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        self.assertTrue(mob.steered)
        self.steer(conn, 3.0, 64.0, 0.7, 450.0)
        self.assertEqual((mob.x, mob.y, mob.z, mob.yaw, mob.on_ground), (3.0, 64.0, 0.7, 90.0, True))
        self.assertEqual((conn.x, conn.z), (3.0, 0.7))
        self.tick(5)
        self.assertEqual((mob.x, mob.z), (3.0, 0.7))             # the server does not move it
        self.assertEqual(self.packets(conn, MOVE_VEHICLE), [])
        for place in ((30.0, 64.0, 0.7), (3.0, 62.0, 0.7)):     # too far, into the ground
            self.steer(conn, *place)
            self.assertEqual((mob.x, mob.y, mob.z), (3.0, 64.0, 0.7))
        self.assertEqual(self.packets(conn, MOVE_VEHICLE), [struct.pack(">dddff", 3.0, 64.0, 0.7, 90.0, 0.0)] * 2)
        self.steer(conn, float("nan"), 64.0, 0.7)
        self.assertEqual(mob.x, 3.0)
        mob.saddlebags.items[0] = None
        self.steer(conn, 4.0, 64.0, 0.7)
        self.assertEqual(mob.x, 3.0)

    def test_walls_stop_it_and_one_block_does_not(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        air = self.server.get_block_at
        with mock.patch.object(self.server, "get_block_at", lambda x, y, z: 1 if x == 4 and y < 66 else air(x, y, z)):
            self.steer(conn, 7.5, 64.0, 0.5)                    # through the wall
            self.assertEqual(mob.x, 2.5)
        with mock.patch.object(self.server, "get_block_at", lambda x, y, z: 1 if x >= 4 and y < 65 else air(x, y, z)):
            self.steer(conn, 3.6, 65.0, 0.5)
            self.assertEqual((mob.x, mob.y), (3.6, 65.0))

    def test_a_deep_fall_hurts_both(self):
        conn = self.player()
        conn.health = 20.0
        mob = self.horse(owner=conn, saddle=True)
        mob.y = 76.0
        mob.on_ground = False
        conn.y = 76.0
        self.a.run(riding.get_on(mob, conn, self.server))
        with mock.patch("handlers.play.join._damage_player", new=mock.AsyncMock()) as hurt:
            for y in (72.0, 68.0, 65.0, 64.0):
                self.manager.tick_stamp += 1
                self.steer(conn, 2.5, y, 0.5)
        self.assertEqual(mob.health, 17.0)                      # (11 - 6) * 0.5: the last tick does not count
        self.assertEqual(hurt.await_args.args[1], 3.0)

    def test_one_long_move_to_the_ground_is_a_fall(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        mob.y = 73.9
        mob.on_ground = False
        self.a.run(riding.get_on(mob, conn, self.server))
        with mock.patch("handlers.play.join._damage_player", new=mock.AsyncMock()):
            self.steer(conn, 2.5, 64.0, 0.5)
        self.assertEqual(mob.health, 18.0)                      # (8.9 - 6) * 0.5

    def test_no_way_through_floors_and_ceilings(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        air = self.server.get_block_at
        with mock.patch.object(self.server, "get_block_at", lambda x, y, z: 0 if 58 <= y < 63 else 1 if y == 68 else air(x, y, z)):
            for y in (59.0, 69.0):
                self.manager.tick_stamp += 1
                self.steer(conn, 2.5, y, 0.5)
                self.assertEqual(mob.y, 64.0)
        self.assertEqual(len(self.packets(conn, MOVE_VEHICLE)), 2)

    def test_many_moves_in_one_tick_count_together(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        for k in range(1, 21):
            self.steer(conn, 2.5 + 4.0 * k, 64.0, 0.5)
        self.assertEqual(mob.x, 10.5)
        from world import mob_physics
        with mock.patch.object(mob_physics, "collide", side_effect=AssertionError):
            self.steer(conn, 10.6, 64.0, 0.5)
        self.manager.tick_stamp += 1
        self.steer(conn, 14.5, 64.0, 0.5)
        self.assertEqual(mob.x, 14.5)

    def test_a_saddled_wild_horse_still_throws_its_rider_off(self):
        conn = self.player()
        mob = self.horse(saddle=True)
        mob.ai_enabled = True
        self.a.run(riding.get_on(mob, conn, self.server))
        self.assertTrue(mob.steered)                            # AbstractHorse.getControllingPassenger
        with mock.patch.object(horse._rng, "randrange", lambda *n: 0 if n[0] == 25 else n[0] - 1):
            self.tick(4)
        self.assertEqual((conn.vehicle, mob.passenger, mob.temper), (None, None, 5))

    def test_nothing_is_left_in_the_menu_of_a_dead_horse(self):
        from handlers.play.combat import damage_mob
        from world.inventory_interactions import _click_basic, _click_shift
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        conn.sneaking = True
        self.click(conn, mob)
        window = conn._open_window_id
        conn.inventory_obj.set_slot(3, ItemStack("minecraft:iron_horse_armor", 1))
        self.assertTrue(damage_mob(self.server, mob, 100.0))
        _click_basic(conn, ("block", 0), 0)
        _click_shift(conn, window, ("player", 3))
        self.assertIsNone(conn.inventory_obj.carried_item)
        self.assertEqual(conn.inventory_obj.get_slot(3).count, 1)
        self.assertEqual([item for item in self.items() if item[0] == "saddle"], [("saddle", 1)])
        self.tick()
        self.assertIsNone(conn._open_window_id)
        self.assertFalse(self.a.run(riding.open_menu(conn, self.server, mob)))

    def test_the_rider_falls_off_a_dead_horse(self):
        from handlers.play.combat import damage_mob
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        self.assertTrue(damage_mob(self.server, mob, 100.0))
        self.tick()
        self.assertIsNone(conn.vehicle)
        self.assertIn(("saddle", 1), self.items())

    def test_a_dead_rider_leaves_the_horse(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        conn._dead = True
        self.tick()
        self.assertEqual((conn.vehicle, mob.passenger), (None, None))

    def test_positions_of_a_passenger_do_not_count(self):
        from handlers.play.movement import _handle_player_position, _handle_player_position_rotation
        conn = self.player()
        mob = self.horse(owner=conn)
        self.click(conn, mob)
        before = conn.x, conn.y, conn.z
        self.a.run(_handle_player_position(conn, struct.pack(">dddB", 50.0, 64.0, 0.0, 1), self.server))
        self.a.run(_handle_player_position_rotation(conn, struct.pack(">dddffB", 50.0, 64.0, 0.0, 33.0, 5.0, 1), self.server))
        self.assertEqual((conn.x, conn.y, conn.z, conn.yaw), (*before, 33.0))

    def test_a_jump_makes_it_rear(self):
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.action(conn, 5, 80)
        self.click(conn, mob)
        self.assertFalse(mob.rearing)
        self.action(conn, 5, 80)
        self.assertEqual(horse.flags(mob), 2 | 4 | 32)
        self.tick(25)
        self.assertEqual(horse.flags(mob), 2 | 4)

    def test_teleports_take_the_player_off(self):
        from commands.vanilla.essentials import teleport
        conn = self.player()
        mob = self.horse(owner=conn)
        self.click(conn, mob)
        with mock.patch("commands.vanilla.essentials._is_player", lambda target: target is conn):
            self.a.run(teleport(self.server, conn, 20.0, 70.0, 20.0))
        self.tick()
        self.assertEqual((conn.vehicle, conn.x, mob.passenger), (None, 20.0, None))


    def test_minecarts_take_their_passenger_along_as_well(self):
        from commands.vanilla.essentials import teleport
        from world.minecart import MinecartEntity, mount
        conn = self.player()
        cart = MinecartEntity(900, 2.5, 64.0, 0.5, "minecart")
        self.manager.add_entity(cart)
        self.assertTrue(mount(cart, conn, self.server))
        self.tick()
        self.streamed.reset_mock()
        cart.x = 40.5                                           # another chunk
        self.tick()
        self.assertAlmostEqual(conn.x, 40.5)
        self.streamed.assert_called_once_with(conn, self.server)
        with mock.patch("commands.vanilla.essentials._is_player", lambda target: target is conn):
            self.a.run(teleport(self.server, conn, 2.0, 70.0, 2.0))
        self.assertEqual((conn.vehicle, cart.passenger, conn.x), (None, None, 2.0))
        mount(cart, conn, self.server)
        conn._dead = True
        self.tick()
        self.assertEqual((conn.vehicle, cart.passenger), (None, None))


class Care(Base):
    def test_food(self):
        conn = self.player("wheat", 9)
        mob = self.horse()
        self.click(conn, mob)                                   # nothing but the temper
        self.assertEqual((mob.temper, self.slot(conn), horse.flags(mob)), (3, ("wheat", 8), 64))
        mob.tame = True
        self.click(conn, mob)                                   # full: not wanted, and nobody gets on
        self.assertEqual((self.slot(conn), conn.vehicle), (("wheat", 8), None))
        mob.set_health(10.0)
        self.click(conn, mob)
        self.assertEqual((mob.health, mob.temper, self.slot(conn)), (12.0, 6, ("wheat", 7)))
        foal = self.horse(age=-24000)
        self.click(conn, foal)
        self.assertEqual(foal.age, -24000 + 400)

    def test_a_wild_one_gets_angry_at_other_items(self):
        conn = self.player("stick", 1)
        mob = self.horse()
        self.click(conn, mob)
        self.assertTrue(mob.rearing)
        self.assertIsNone(conn.vehicle)

    def test_saddle_and_armor_by_hand(self):
        conn = self.player("saddle", 1)
        mob = self.horse()
        self.click(conn, mob)
        self.assertEqual(self.slot(conn), ("saddle", 1))        # only on tame ones
        mob.tame, mob.rearing = True, 0
        self.click(conn, mob)
        self.assertTrue(horse.saddled(mob))
        self.assertIsNone(self.slot(conn))
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:diamond_horse_armor", 1))
        self.click(conn, mob)
        self.assertEqual(mob.saddlebags.items[1].item_id, "minecraft:diamond_horse_armor")
        self.assertIsNone(conn.vehicle)
        from handlers.play.combat import _after_armor
        self.assertAlmostEqual(_after_armor(mob, 10.0, "minecraft:player_attack"), 10.0 * (1 - (11 - 10 / 2.5) / 25))
        version = mob.equipment_version
        self.tick()
        self.assertEqual(mob.equipment_version, version + 1)
        from world.mob_equipment import payload
        self.assertIn(b"\x85\x00\x06\x01", payload(mob))         # head: empty, then the body

    def test_donkeys_take_a_chest_but_no_armor(self):
        conn = self.player("chest", 2)
        mob = self.horse("donkey", owner=conn)
        self.click(conn, mob)
        self.assertEqual((len(mob.saddlebags.items), self.slot(conn)), (17, ("chest", 1)))
        self.assertFalse(horse.may_place(mob.saddlebags, 1, "minecraft:iron_horse_armor"))
        mob.saddlebags.items[5] = ItemStack("minecraft:dirt", 7)
        from handlers.play.combat import damage_mob
        damage_mob(self.server, mob, 100.0)
        self.assertEqual([i for i in self.items() if i[0] in ("dirt", "chest")], [("dirt", 7), ("chest", 1)])

    def test_the_menu(self):
        from handlers.play import _player_window_slot_to_inventory
        from world.inventory_interactions import _click_shift, window_slot_location
        conn = self.player("saddle", 1)
        mob = self.horse("donkey", owner=conn)
        horse.set_chest(mob, True)
        conn.sneaking = True
        self.click(conn, mob)
        window = conn._open_window_id
        self.assertEqual(self.packets(conn, OPEN_HORSE), [bytes([window]) + b"\x05" + struct.pack(">i", mob.entity_id)])
        place = lambda slot: window_slot_location(conn, window, slot, _player_window_slot_to_inventory)  # noqa: E731
        self.assertEqual((place(0), place(16), place(17), place(44), place(52)),
                         (("block", 0), ("block", 16), ("player", 9), ("player", 0), ("player", 8)))
        _click_shift(conn, window, place(44))
        self.assertTrue(horse.saddled(mob))
        conn.inventory_obj.set_slot(3, ItemStack("minecraft:dirt", 20))
        _click_shift(conn, window, ("player", 3))
        self.assertEqual(mob.saddlebags.items[2].count, 20)
        mob.x = 60.0
        self.tick()
        self.assertEqual(self.packets(conn, CLOSE), [bytes([window])])
        self.assertIsNone(conn._open_window_id)

    def test_a_horse_without_a_chest_sends_other_items_to_the_hotbar(self):
        from world.inventory_interactions import _click_shift
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        self.click(conn, mob)
        self.action(conn, 7)
        self.assertEqual(len(self.packets(conn, OPEN_HORSE)), 1)
        conn.inventory_obj.set_slot(12, ItemStack("minecraft:dirt", 20))
        _click_shift(conn, conn._open_window_id, ("player", 12))
        self.assertEqual(conn.inventory_obj.get_slot(0).count, 20)
        self.assertEqual(len(mob.saddlebags.items), 2)

    def test_breeding(self):
        conn = self.player("golden_carrot", 9)
        for kinds, child in ((("horse", "horse"), "horse"), (("horse", "donkey"), "mule"), (("donkey", "donkey"), "donkey")):
            with self.subTest(kinds=kinds):
                self.manager.entities.clear()
                self.manager._by_kind.clear()
                pair = [self.horse(kind, owner=conn, x=2.0 + k) for k, kind in enumerate(kinds)]
                for mob in pair:
                    self.click(conn, mob)
                    self.assertEqual(mob.in_love, 600)
                self.tick(90)
                foal, = self.babies()
                self.assertEqual(foal.mob_type, child)
                self.assertTrue(15.0 <= foal.max_health <= 30.0)
                self.assertEqual(foal.health, foal.max_health)

    def test_mules_do_not_breed(self):
        conn = self.player("golden_carrot", 9)
        pair = [self.horse("mule", owner=conn, x=2.0 + k) for k in range(2)]
        for mob in pair:
            self.click(conn, mob)
        self.tick(90)
        self.assertEqual(self.babies(), [])

    def test_entity_data_and_nbt(self):
        from handlers.play.entities import build_mob_data
        conn = self.player()
        mob = self.horse(owner=conn, saddle=True)
        mob.coat, mob.temper = 3 | 2 << 8, 40
        mob.saddlebags.items[1] = ItemStack("minecraft:iron_horse_armor", 1)
        self.assertTrue(build_mob_data(mob).endswith(b"\x11\x00\x06" + b"\x12\x01" + write_varint(515) + b"\xff"))
        copy = self.mob("horse")
        load_mob(copy, save(mob))
        self.assertEqual((copy.coat, copy.temper, copy.tame, copy.owner, copy.worn), (515, 40, True, mob.owner, horse._worn(mob)))
        tag = save(mob)
        tag["body_armor_item"] = {"id": "minecraft:stone", "count": 1}
        load_mob(copy := self.mob("horse"), tag)
        self.assertIsNone(copy.saddlebags.items[1])
        mule = self.horse("mule", owner=conn)
        horse.set_chest(mule, True)
        mule.saddlebags.items[4] = ItemStack("minecraft:dirt", 3)
        self.assertTrue(build_mob_data(mule).endswith(b"\x11\x00\x02\x12\x08\x01\xff"))
        tag = save(mule)
        self.assertEqual([(number(i["Slot"]), i["id"]) for i in tag["Items"]], [(2, "minecraft:dirt")])
        load_mob(copy := self.mob("mule"), tag)
        self.assertEqual(copy.saddlebags.items[4].count, 3)

    def test_what_they_are_born_with(self):
        group, rng = {}, random.Random(3)
        herd = [self.mob("horse") for _ in range(30)]
        for mob in herd:
            spawning.finalize_spawn(mob, rng, group, self.server)
        self.assertEqual(len({mob.coat & 255 for mob in herd}), 1)
        self.assertGreater(len({mob.coat >> 8 for mob in herd}), 1)
        for name, (low, high) in horse.RANGES.items():
            values = [mob.attributes.value(name) for mob in herd]
            self.assertTrue(low <= min(values) < max(values) <= high, name)
        grass, sand = state("grass_block"), state("sand")
        self.assertTrue(spawning.can_spawn("passive", "donkey", 0, 0, grass))
        self.assertFalse(spawning.can_spawn("passive", "horse", 0, 0, sand))


class Roaming(unittest.TestCase):
    """On the stone field of the path finding tests"""

    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (horse, animals):
            module._rng.seed(7)

    def test_a_wild_horse_carries_its_rider_about(self):
        conn = self.server.player(0.5, 0.5)
        mob = self.server.mob("horse")
        conn.vehicle, mob.passenger = mob, conn
        conn.alive = True
        far = 0.0
        for _ in range(40):
            self.manager.tick()
            far = max(far, abs(mob.x - 0.5) + abs(mob.z - 0.5))
        self.assertGreater(far, 2.0)

    def test_horses_walk_up_a_block_without_a_jump(self):
        from world.pathfinding import walk
        self.server.fill((3, 64, -40), (60, 64, 40), "stone")
        mob = self.server.mob("horse")
        highest = 0.0
        with mock.patch.dict("world.entities._OWN_AI", {"horse": lambda m, s: walk(m, s, 8.5, 65.0, 0.5, 0.1) or True}):
            for _ in range(200):
                self.manager.tick()
                highest = max(highest, mob.y)
        self.assertEqual((mob.y, highest), (65.0, 65.0))

    def test_they_come_for_golden_carrots_not_for_wheat(self):
        conn = self.server.player(6.5, 0.5)
        mob = self.server.mob("horse")
        stack = types.SimpleNamespace(item_id="minecraft:wheat", is_empty=False)
        conn.inventory_obj.get_slot = lambda n: stack
        self.assertIsNone(self.server.run(60, lambda: mob.tempted))
        stack.item_id = "minecraft:golden_carrot"
        self.assertIsNotNone(self.server.run(300, lambda: mob.distance_squared_to(conn.x, conn.y, conn.z) < 7.0))


if __name__ == "__main__":
    unittest.main()
