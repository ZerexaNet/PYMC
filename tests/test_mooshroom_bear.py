"""Mooshrooms and polar bears (vanilla 1.21.1)."""

import struct
import unittest
from unittest import mock

from protocol.data_types import write_string
from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, mooshroom, polar_bear, spawning, wolf
from world.entity_nbt import load_mob, save
from world.monsters import was_hurt
from world.snbt import number

PARTICLE = 0x29


class Mooshrooms(test_animals.Base):
    def test_a_bowl_of_stew(self):
        conn = self.player("bowl", 2)
        one = self.mob("mooshroom")
        self.click(conn, one)
        self.assertEqual((self.slot(conn), self.slot(conn, 1)), (("bowl", 1), ("mushroom_stew", 1)))
        self.click(conn, self.mob("mooshroom", age=-100))
        self.assertEqual(self.slot(conn), ("bowl", 1))

    def test_creative_gets_a_stew_every_time(self):
        conn = self.player("bowl", 1, gamemode="creative")
        for _ in range(2):
            self.click(conn, self.mob("mooshroom"))
        self.assertEqual([self.slot(conn, n) for n in range(3)],
                         [("bowl", 1), ("mushroom_stew", 1), ("mushroom_stew", 1)])

    def test_it_is_a_cow_as_well(self):
        conn = self.player("bucket", 1)
        one = self.mob("mooshroom")
        self.click(conn, one)
        self.assertEqual(self.slot(conn), ("milk_bucket", 1))
        self.assertTrue(animals.is_food(one, "minecraft:wheat"))

    def test_a_brown_one_eats_a_flower_for_the_next_stew(self):
        conn = self.player("poppy", 3)
        red, brown = self.mob("mooshroom"), self.mob("mooshroom")
        brown.coat = "brown"
        self.assertFalse(self.click(conn, red))
        self.click(conn, brown)
        self.click(conn, brown)                                 # not another one
        self.assertEqual((self.slot(conn), brown.stew), (("poppy", 2), ("night_vision", 100)))
        copy = self.mob("mooshroom")
        load_mob(copy, save(brown))
        self.assertEqual((copy.coat, copy.stew), ("brown", ("night_vision", 100)))
        conn.inventory_obj.set_slot(0, None)
        from world.inventory import ItemStack
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:bowl", 1))
        self.click(conn, brown)
        stew = conn.inventory_obj.get_slot(0)
        self.assertEqual((stew.item_id, stew.nbt["suspicious_stew_effects"], brown.stew),
                         ("minecraft:suspicious_stew", [{"id": "night_vision", "duration": 100}], None))

    def test_shears_make_it_a_cow(self):
        conn = self.player("shears", 1)
        one = self.mob("mooshroom")
        one.set_health(6.0)
        one.custom_name = '"Moo"'
        self.click(conn, one)
        cow, = [m for m in self.manager.of_kind("mob")]
        self.assertEqual((cow.mob_type, cow.health, cow.custom_name, cow.x), ("cow", 6.0, '"Moo"', 2.5))
        self.assertEqual(self.items(), [("red_mushroom", 1)] * 5)
        self.assertEqual(conn.inventory_obj.get_slot(0).damage, 1)
        particle, = [payload for pid, payload in conn.sent if pid == PARTICLE]
        self.assertEqual(particle[1:25], struct.pack(">ddd", 2.5, 64.7, 0.5))

    def test_lightning_changes_the_colour_and_does_no_harm(self):
        from network.server import MinecraftServer as Server
        from types import SimpleNamespace
        one, cow = self.mob("mooshroom"), self.mob("cow")
        server = SimpleNamespace(entity_manager=self.manager, get_online_players=lambda: [])
        with mock.patch("handlers.play.broadcast_entity_spawn", new=mock.AsyncMock()), \
                mock.patch("world.lightning.power_lightning_rod", return_value=False), \
                mock.patch.object(self.manager, "create_lightning", return_value=None, create=True), \
                mock.patch("world.lightning.hit_by", lambda bolt, found: list(found)), \
                mock.patch("handlers.play.combat.damage_mob") as damage:
            self.a.run(Server._strike_lightning(server, 2.5, 64.0, 0.5))
        self.assertEqual((one.coat, one.health), ("brown", 10.0))
        self.assertEqual([call.args[1] for call in damage.call_args_list], [cow])

    def test_calves(self):
        red, brown = self.mob("mooshroom"), self.mob("mooshroom")
        brown.coat = "brown"
        with mock.patch.object(mooshroom._rng, "randrange", lambda n: 0):
            self.assertEqual(mooshroom.child_coat(red, red), "brown")       # 1 in 1024
            self.assertIn(mooshroom.child_coat(red, brown), ("red", "brown"))
        self.assertEqual(animals.offspring(red, red, self.server).mob_type, "mooshroom")

    def test_entity_data_and_ground(self):
        from handlers.play.entities import build_mob_data
        self.assertTrue(build_mob_data(self.mob("mooshroom")).endswith(b"\x11\x04" + write_string("red") + b"\xff"))
        self.assertTrue(spawning.can_spawn("passive", "mooshroom", 0, 0, state("mycelium")))
        self.assertFalse(spawning.can_spawn("passive", "mooshroom", 0, 0, state("grass_block")))


class Bears(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        for module in (polar_bear, wolf, animals):
            module._rng.seed(5)

    def bear(self, x=0.5, age=0):
        mob = self.server.mob("polar_bear", x)
        animals.set_age(mob, age)
        return mob

    def player(self, x):
        player = self.server.player(x, 0.5)
        player.health, player.uuid = 20.0, "00000000-0000-0000-0000-000000000001"
        return player

    def test_it_leaves_players_alone_without_a_cub(self):
        self.player(5.5)
        mob = self.bear()
        self.assertIsNone(self.server.run(400, lambda: mob.prey is not None))

    def test_it_attacks_for_a_cub_after_it_stood_up(self):
        player = self.player(6.5)
        mob, cub = self.bear(), self.bear(-3.5, age=-24000)
        stood, bites = [], []
        for _ in range(200):
            self.server.entity_manager.tick()
            stood.append(mob.standing)
            bites = [e for e in self.server.entity_manager.mob_events if e[0] == "bite"]
            if bites:
                break
        self.assertEqual((bites[0][1], bites[0][2], mob.prey_why), (mob, player, polar_bear.CUBS))
        self.assertIn(True, stood)
        self.assertFalse(mob.standing)
        self.assertIsNone(cub.prey)

    def test_it_forgets_who_goes_further_than_ten_blocks(self):
        player = self.player(6.5)
        mob = self.bear()
        self.bear(-3.5, age=-24000)
        self.assertIsNotNone(self.server.run(300, lambda: mob.prey is player))
        player.x = mob.x + 12.0
        self.server.run(3, lambda: False)
        self.assertIsNone(mob.prey)

    def test_hitting_a_cub_calls_the_adults(self):
        player = self.player(6.5)
        mob, cub, other = self.bear(), self.bear(1.5, age=-24000), self.bear(2.5, age=-24000)
        self.server.entity_manager.tick()
        mob.prey, mob.prey_why = None, 99
        was_hurt(cub, self.server, player)
        self.assertEqual((mob.prey, mob.prey_why, cub.prey, other.prey), (player, wolf.HURT, None, None))
        self.assertEqual(cub.panic_ticks, 40)

    def test_an_adult_fights_back_and_runs_from_fire_only(self):
        player = self.player(6.5)
        mob = self.bear()
        was_hurt(mob, self.server, player)
        self.assertEqual((mob.prey, mob.panic_ticks), (player, 0))
        mob = self.bear()
        was_hurt(mob, self.server, None)
        self.assertEqual((mob.prey, mob.panic_ticks), (None, 40))

    def test_data_saves_and_spawning(self):
        from handlers.play.entities import build_mob_data
        mob = self.bear()
        mob.standing, mob.anger_ticks = True, 77
        self.assertTrue(build_mob_data(mob).endswith(b"\x11\x08\x01\xff"))
        tag = save(mob)
        self.assertEqual(number(tag["AngerTime"]), 77)
        load_mob(copy := self.bear(), tag)
        self.assertEqual((copy.anger_ticks, copy.max_health), (77, 30.0))
        self.assertFalse(animals.is_food(mob, "minecraft:cod"))
        ice, grass = state("ice"), state("grass_block")
        spawn = lambda ground, biome: spawning.can_spawn("passive", "polar_bear", 0, 0, ground, biome)  # noqa: E731
        self.assertTrue(spawn(ice, "minecraft:frozen_ocean"))
        self.assertFalse(spawn(ice, "minecraft:snowy_plains"))
        self.assertTrue(spawn(grass, "minecraft:snowy_plains"))
        self.assertFalse(spawn(grass, "minecraft:deep_frozen_ocean"))
        self.assertFalse(spawning.can_spawn("hostile", "zombie", 0, 0, ice))

    def test_the_second_one_of_a_group_is_a_cub(self):
        import random
        group = {}
        found = [self.bear(), self.bear()]
        for mob in found:
            spawning.finalize_spawn(mob, random.Random(1), group)
        self.assertEqual([mob.age < 0 for mob in found], [False, True])


if __name__ == "__main__":
    unittest.main()
