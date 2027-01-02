"""Goats and goat horns (vanilla 1.21.1)."""

import random
import types
import unittest
import uuid
from unittest import mock

from protocol.data_types import write_varint
from tests import test_animals
from tests.test_pathfinding import Server as Field
from world import animals, goat, spawning
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack, decode_slot_entry, encode_slot_entry
from world.snbt import number


class Herd(Field):
    """A field with what the goats tell the clients"""

    def __init__(self):
        super().__init__()
        self.config, self.events = {"difficulty": "normal"}, []

    def run(self, ticks, until=None):
        for k in range(ticks):
            self.entity_manager.tick()
            self.events += self.entity_manager.mob_events
            self.entity_manager.mob_events.clear()
            if until is not None and until():
                return k
        return None

    def sounds(self):
        return [event[2] for event in self.events if event[0] == "sound"]


class Ramming(unittest.TestCase):
    def setUp(self):
        self.server = Herd()
        self.goat = self.server.mob("goat")
        self.goat.goat.leap_wait = 10 ** 6

    def hits(self):
        return [event for event in self.server.events if event[0] == "ram"]

    def test_it_takes_a_run_and_hits_the_player(self):
        player = self.server.player(3.5, 0.5)
        self.server.run(160, self.hits)
        (_, mob, target, way), = self.hits()
        self.assertEqual((mob, target), (self.goat, player))
        start = self.goat.goat
        self.assertIsNone(start.ram)
        self.assertTrue(600 <= start.ram_wait <= 6000)
        self.assertGreater(max(map(abs, way)), 0.99)            # along an axis
        self.assertEqual(self.server.sounds(), ["entity.goat.prepare_ram", "entity.goat.ram_impact"])
        statuses = [event[2] for event in self.server.events if event[0] == "status"]
        self.assertEqual(statuses, [58, 59])

    def test_the_run_is_four_to_seven_blocks_and_fast(self):
        self.server.player(3.5, 0.5)
        self.server.run(160, lambda: self.goat.goat.ram is not None and self.goat.goat.ram.edge is not None)
        ram = self.goat.goat.ram
        self.assertTrue(4 <= abs(self.goat.x - 3.5) + abs(self.goat.z - 0.5) <= 7.5)
        self.assertEqual(sum(abs(v - w) for v, w in zip(ram.edge, (3.5, 0.5))), 0.5)
        x, z = self.goat.x, self.goat.z
        self.server.run(2)
        self.assertGreater(abs(self.goat.x - x) + abs(self.goat.z - z), 0.7)

    def test_it_starts_again_when_the_target_moves(self):
        player = self.server.player(3.5, 0.5)
        self.server.run(160, lambda: self.goat.goat.ram is not None and self.goat.goat.ram.aiming is not None)
        player.x += 1.0
        self.server.run(1)
        self.assertIsNone(self.goat.goat.ram.aiming)
        self.assertEqual(self.goat.goat.ram.at, (4, 64, 0))

    def test_no_room_no_ram(self):
        self.server.fill((-3, 64, -3), (-3, 66, 3), "stone")
        self.server.fill((3, 64, -3), (3, 66, 3), "stone")
        self.server.fill((-3, 64, -3), (3, 66, -3), "stone")
        self.server.fill((-3, 64, 3), (3, 66, 3), "stone")
        self.server.player(1.5, 1.5)
        self.server.run(3)
        self.assertEqual((self.goat.goat.ram, self.goat.goat.ram_wait), (None, 600 - 2))

    def test_whom_it_rams(self):
        for kind, ok in (("sheep", True), ("zombie", True), ("goat", False)):
            other = self.server.mob(kind, 4.5)
            other.invulnerable = False
            self.assertEqual(goat._may_ram(other, self.server), ok)
        creative, player = self.server.player(4.5, 0.5), self.server.player(5.5, 0.5, name="Alex")
        creative.gamemode = "creative"
        self.assertEqual([goat._may_ram(p, self.server) for p in (creative, player)], [False, True])
        self.server.config["difficulty"] = "peaceful"
        self.assertFalse(goat._may_ram(player, self.server))

    def charge(self, block, z=0.5):
        self.server.fill((6, 64, -2), (6, 66, 2), block)
        ram = self.goat.goat.ram = goat.Ram(self.server.player(5.5, 9.5), 0)
        ram.at, ram.edge, ram.way, ram.since = (5, 64, 0), (6.0, 0.5), (1.0, 0.0), self.goat.age_ticks
        self.server.run(40, lambda: self.goat.goat.ram is None)

    def test_rocks_break_a_horn(self):
        self.charge("stone")
        horn, = self.server.entity_manager.of_kind("item")
        self.assertEqual(horn.item_name, "minecraft:goat_horn")
        self.assertIn(horn.item_stack().nbt["instrument"],
                      [f"minecraft:{name}_goat_horn" for name in goat.REGULAR_HORNS])
        self.assertNotEqual(self.goat.goat.left_horn, self.goat.goat.right_horn)
        self.assertEqual(self.server.sounds(), ["entity.goat.ram_impact", "entity.goat.horn_break"])
        self.assertIn(horn.entity_id, self.server._pending_entity_spawns)

    def test_planks_do_not(self):
        self.charge("oak_planks")
        self.assertEqual((self.server.entity_manager.of_kind("item"), self.server.sounds()), ([], []))

    def test_two_horns_and_no_more(self):
        self.assertEqual([goat.drop_horn(self.goat, self.server) for _ in range(3)], [True, True, False])


class Leaping(unittest.TestCase):
    def setUp(self):
        self.server = Herd()
        goat._rng.seed(7)

    def on_a_pillar(self):
        """A goat on top of a pillar, with another one near by"""
        self.server.fill((-9, 60, -9), (9, 63, 9), "lava")
        self.server.fill((0, 60, 0), (0, 63, 0), "stone")
        self.server.fill((4, 60, 0), (4, 64, 0), "stone")
        mob = self.server.mob("goat")
        mob.goat.ram_wait = 10 ** 6
        return mob

    def test_it_jumps_to_where_it_cannot_walk(self):
        mob = self.on_a_pillar()
        ticks = self.server.run(80, lambda: mob.goat.flying)
        self.assertGreaterEqual(ticks, goat.LEAP_AIM_TICKS)
        self.assertEqual((mob.own_data()[0], round(mob.profile["width"], 2)), ((6, "pose", 6), 0.63))
        self.server.run(60, lambda: not mob.goat.flying)
        self.assertEqual((int(mob.x), mob.y, int(mob.z)), (4, 65.0, 0))
        self.assertEqual(self.server.sounds(), ["entity.goat.long_jump", "entity.goat.step"])
        self.assertTrue(600 <= mob.goat.leap_wait <= 1200)
        self.assertNotIn("width", mob.profile)

    def test_it_makes_room_next_to_a_wall(self):
        self.server.fill((2, 64, -3), (2, 67, 3), "stone")
        mob = self.server.mob("goat", 1.6)
        mob.goat.flying = 5                                     # lands with the small box, 0.315 to each side
        mob.refresh_profile()
        self.server.run(1)
        self.assertEqual(mob.goat.flying, 0)
        self.assertLessEqual(mob.x + 0.45, 2.0 + 1.0e-6)

    def test_flat_ground_is_no_reason(self):
        mob = self.server.mob("goat")
        mob.goat.ram_wait = 10 ** 6
        mob._rng.random = lambda: 0.5
        self.server.run(45, lambda: mob.goat.leap_wait)
        self.assertEqual((mob.goat.flying, self.server.sounds(), (mob.x, mob.z)), (0, [], (0.5, 0.5)))
        self.assertTrue(250 <= mob.goat.leap_wait <= 600)

    def test_too_far_and_walled_in(self):
        mob = self.on_a_pillar()
        self.assertIsNotNone(goat.jump_speed(mob, self.server, (4, 65, 0)))
        self.assertIsNone(goat.jump_speed(mob, self.server, (40, 65, 0)))
        self.server.fill((2, 64, -9), (2, 90, 9), "stone")
        self.assertIsNone(goat.jump_speed(mob, self.server, (4, 65, 0)))


class Keeping(test_animals.Base):
    def goat(self, **values):
        mob = self.mob("goat", **values)
        mob.goat.ram_wait = mob.goat.leap_wait = 10 ** 6
        return mob

    def test_milk_and_wheat(self):
        conn = self.player("bucket", 1)
        one = self.goat()
        one.goat.screaming = True
        with mock.patch("world.animals.play_sound", new=mock.AsyncMock()) as played:
            self.click(conn, one)
            self.assertEqual(self.slot(conn), ("milk_bucket", 1))
            conn.inventory_obj.set_slot(0, ItemStack("minecraft:wheat", 2))
            self.click(conn, one)
        self.assertEqual([call.args[2] for call in played.call_args_list],
                         ["entity.goat.screaming.milk", "entity.goat.screaming.eat"])
        self.assertEqual((one.in_love, self.slot(conn)), (600, ("wheat", 1)))

    def test_babies_have_no_horns_until_they_grow(self):
        one, two = self.goat(), self.goat()
        one.goat.screaming = two.goat.screaming = True
        child = animals.offspring(one, two, self.server)
        self.assertEqual((child.goat.screaming, child.goat.left_horn, child.goat.right_horn,
                          child.attributes.value("generic.attack_damage")), (True, False, False, 1.0))
        animals.set_age(child, 0)
        self.assertEqual((child.goat.left_horn, child.goat.right_horn,
                          child.attributes.value("generic.attack_damage")), (True, True, 2.0))

    def test_what_a_wild_one_looks_like(self):
        rng, seen = random.Random(3), []
        for _ in range(1500):
            mob = self.goat()
            spawning.finalize_spawn(mob, rng, {})
            seen.append((mob.goat.screaming, mob.goat.left_horn and mob.goat.right_horn))
            self.manager.remove_entity(mob.entity_id)
        self.assertTrue(15 <= sum(s for s, _ in seen) <= 48)
        self.assertTrue(110 <= sum(not both for _, both in seen) <= 190)

    def test_it_is_saved(self):
        one = self.goat()
        one.goat.screaming, one.goat.left_horn, one.goat.ram_wait, one.goat.leap_wait = True, False, 77, 0
        tag = save(one)
        self.assertEqual(tag["Brain"], {"memories": {"minecraft:ram_cooldown_ticks": {"value": 77}}})
        self.assertEqual([number(tag[k]) for k in ("IsScreamingGoat", "HasLeftHorn", "HasRightHorn")], [1, 0, 1])
        copy = self.goat()
        load_mob(copy, tag)
        self.assertEqual([getattr(copy.goat, k) for k in ("screaming", "left_horn", "right_horn", "ram_wait", "leap_wait")],
                         [True, False, True, 77, 0])

    def test_the_hit(self):
        """It throws the target away, and makes it neither angry nor afraid"""
        one, sheep, wolf = self.goat(), self.mob("sheep"), self.mob("wolf")
        for target in (sheep, wolf):
            health = target.health
            with mock.patch("handlers.play.combat._broadcast_entity_hurt", new=mock.AsyncMock()):
                self.a.run(goat.strike(one, target, (1.0, 0.0), self.server))
            self.assertEqual((target.health, target.panic_ticks, target.prey, target.vy), (health - 2.0, 0, None, 0.4))
            self.assertAlmostEqual(target.vx, 0.2 + 0.6 * 1.65 * 2.5, 5)
        baby = self.goat(age=-500)
        pig = self.mob("pig")
        with mock.patch("handlers.play.combat._broadcast_entity_hurt", new=mock.AsyncMock()):
            self.a.run(goat.strike(baby, pig, (0.0, -1.0), self.server))
        self.assertEqual(pig.health, 9.0)
        self.assertAlmostEqual(pig.vz, -0.2 - 0.6 * 1.65, 5)

    def test_where_they_spawn(self):
        from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE as states
        for name, ok in (("stone", True), ("snow_block", True), ("packed_ice", True), ("gravel", True),
                         ("grass_block", True), ("ice", False), ("sand", False)):
            self.assertEqual(spawning.can_spawn("passive", "goat", 0, 0, states["minecraft:" + name]), ok, name)


class Horns(test_animals.Base):
    def test_the_uuid_decides_the_horn(self):
        """java.util.Random(UUID.hashCode()).nextInt(4)"""
        mob = self.mob("goat")
        for value, number_of in (("123e4567-e89b-12d3-a456-426614174000", 2), ("f81d4fae-7dec-11d0-a765-00a0c91e6bf6", 1),
                                 ("6ba7b810-9dad-11d1-80b4-00c04fd430c8", 3), ("ffffffff-0000-0000-0000-000000000000", 1)):
            name = goat.HORNS[number_of]
            mob.uuid_value = uuid.UUID(value)
            self.assertEqual(goat.horn_of(mob).nbt["instrument"], f"minecraft:{name}_goat_horn")
        mob.goat.screaming = True
        self.assertEqual(goat.horn_of(mob).nbt["instrument"], "minecraft:call_goat_horn")

    def test_the_slot(self):
        for k, name in enumerate(goat.HORNS):
            horn = ItemStack("minecraft:goat_horn", 1, nbt={"instrument": f"minecraft:{name}_goat_horn"})
            data = encode_slot_entry(horn)
            self.assertTrue(data.endswith(write_varint(40) + write_varint(k + 1)))
            self.assertEqual(decode_slot_entry(data, 0)[0].nbt, horn.nbt)

    def test_blowing_it(self):
        conn = self.player("goat_horn", 1)
        conn.inventory_obj.get_slot(0).nbt = {"instrument": "minecraft:dream_goat_horn"}
        from handlers.play import item_use
        self.server.play_sound = mock.AsyncMock()
        with mock.patch("world.vibrations.post") as post:
            self.assertTrue(self.a.run(item_use.begin(conn, self.server, 0, 0, conn.inventory_obj.get_slot(0))))
        self.assertEqual(post.call_args.args[1], "instrument_play")
        call, = self.server.play_sound.call_args_list
        self.assertEqual((call.args[1], call.args[2], call.args[4], call.kwargs["exclude"]),
                         ("minecraft:item.goat_horn.sound.7", 16.0, 2, conn))
        self.assertEqual(conn.item_cooldowns, {"minecraft:goat_horn": 140})
        self.assertFalse(self.a.run(item_use.begin(conn, self.server, 0, 0, conn.inventory_obj.get_slot(0))))
        for _ in range(141):
            self.a.run(item_use.tick(conn, self.server))
        self.assertEqual((conn.using, conn.item_cooldowns, self.slot(conn)), (None, {}, ("goat_horn", 1)))
        self.assertEqual(len(self.server.play_sound.call_args_list), 1)


if __name__ == "__main__":
    unittest.main()
