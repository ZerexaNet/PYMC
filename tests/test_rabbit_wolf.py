"""Rabbits and wolves (vanilla 1.21.1)."""

import random
import unittest
import uuid
from unittest import mock

from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, rabbit, spawning, wolf
from world.entity_nbt import load_mob, save
from world.snbt import number


class Plain(test_animals.Base):
    """The clicks, on the flat world of the animal tests"""

    def setUp(self):
        super().setUp()
        self.roll = mock.patch.object(wolf._rng, "randrange", lambda n: 0)
        self.roll.start()
        self.addCleanup(self.roll.stop)

    def dog(self, owner, **values):
        dog = self.mob("wolf", **values)
        wolf.tame(dog, owner, self.server)
        return dog


class Taming(Plain):
    def test_bones_tame_it_one_time_in_three(self):
        conn = self.player("bone", 5)
        one = self.mob("wolf")
        with mock.patch.object(wolf._rng, "randrange", lambda n: 1):
            self.click(conn, one)
        self.assertFalse(one.tame)
        self.assertEqual(self.slot(conn), ("bone", 4))
        self.click(conn, one)
        self.assertEqual((one.tame, one.sitting, one.health, one.max_health), (True, True, 40.0, 40.0))
        self.assertTrue(wolf.is_owner(one, conn))
        self.assertEqual(self.slot(conn), ("bone", 3))
        self.click(conn, one)                                   # a bone is no food: it stands up
        self.assertFalse(one.sitting)
        self.assertEqual(self.slot(conn), ("bone", 3))

    def test_an_angry_one_takes_no_bone(self):
        conn = self.player("bone", 5)
        one = self.mob("wolf")
        one.anger_ticks = 100
        self.click(conn, one)
        self.assertEqual((one.tame, self.slot(conn)), (False, ("bone", 5)))

    def test_an_empty_hand_makes_it_sit_for_the_owner_only(self):
        owner, other = self.player(), self.player()
        dog = self.dog(owner)
        self.click(other, dog)
        self.assertFalse(dog.sitting)
        self.click(owner, dog)
        self.assertTrue(dog.sitting)
        self.tick()
        self.assertTrue(dog.sits)
        self.click(owner, dog)
        self.tick()
        self.assertFalse(dog.sits)

    def test_meat_heals_first_and_then_it_falls_in_love(self):
        conn = self.player("beef", 5)
        dog = self.dog(conn)
        dog.set_health(30.0)
        self.click(conn, dog)
        self.assertEqual((dog.health, dog.in_love), (36.0, 0))
        dog.set_health(40.0)
        self.click(conn, dog)
        self.assertEqual((dog.in_love, dog.sitting), (600, False))

    def test_dye_colours_the_collar(self):
        conn = self.player("blue_dye", 5)
        dog = self.dog(conn)
        self.click(conn, dog)
        self.assertEqual((dog.collar, self.slot(conn), dog.sitting), ("blue", ("blue_dye", 4), False))
        self.click(conn, dog)                                   # has it already: sits
        self.assertEqual((self.slot(conn), dog.sitting), (("blue_dye", 4), True))

    def test_only_dogs_breed_and_the_puppy_has_the_same_owner(self):
        conn = self.player("beef", 9)
        conn.advancement_progress = None
        wild = self.mob("wolf", 2.0), self.mob("wolf", 3.0)
        for one in wild:
            one.in_love = 600
        self.tick(80)
        self.assertEqual(self.babies(), [])
        for one in wild:
            wolf.tame(one, conn, self.server)
            one.coat, one.collar, one.in_love = "snowy", "lime", 600
        self.tick(80)
        child, = self.babies()
        self.assertEqual((child.tame, child.owner, child.coat, child.collar, child.health),
                         (True, wild[0].owner, "snowy", "lime", 40.0))

    def test_entity_data_and_nbt(self):
        conn = self.player()
        conn.uuid = str(uuid.UUID(int=7))
        dog = self.dog(conn)
        dog.coat, dog.collar, dog.sitting, dog.sits = "ashen", "black", True, True
        from handlers.play.entities import build_mob_data
        data = build_mob_data(dog)
        self.assertTrue(data.endswith(b"\x11\x00\x05" + b"\x12\x0d\x01" + uuid.UUID(int=7).bytes + b"\x13\x08\x00"
                                      + b"\x14\x01\x0f" + b"\x15\x01\x00" + b"\x16\x17\x01" + b"\xff"))
        tag = save(dog)
        copy = self.mob("wolf")
        load_mob(copy, tag)
        self.assertEqual((copy.owner, copy.tame, copy.sitting, copy.coat, copy.collar, copy.health, copy.max_health),
                         (dog.owner, True, True, "ashen", "black", 40.0, 40.0))
        one = self.mob("rabbit")
        one.coat = "salt"
        self.assertTrue(build_mob_data(one).endswith(b"\x11\x01\x05\xff"))
        load_mob(copy := self.mob("rabbit"), save(one))
        self.assertEqual((copy.coat, number(save(copy)["RabbitType"])), ("salt", 5))

    def test_taming_counts_for_the_advancements(self):
        conn = self.player("bone", 5)
        conn.advancement_progress = {}
        one = self.mob("wolf")
        one.coat = "rusty"
        self.click(conn, one)
        self.assertIn("tamed_animal", conn.advancement_progress["husbandry/tame_an_animal"])
        self.assertEqual(set(conn.advancement_progress["husbandry/whole_pack"]), {"minecraft:rusty"})


class Wild(unittest.TestCase):
    """Behaviour, on the stone field of the path finding tests"""

    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (wolf, rabbit, animals):
            module._rng.seed(5)
        self.bites = []

    def wolf(self, x=0.5, z=0.5, **values):
        one = self.server.mob("wolf", x, z)
        one.invulnerable = False
        for key, value in values.items():
            setattr(one, key, value)
        return one

    def dog(self, owner, x=0.5, z=0.5):
        dog = self.wolf(x, z)
        dog.tame, dog.owner = True, uuid.UUID(str(owner.uuid))
        return dog

    def player(self, *args, number=1, **values):
        conn = self.server.player(*args, **values)
        conn.uuid, conn.health = str(uuid.UUID(int=number)), 20.0
        return conn

    def run_ticks(self, count, until=lambda: False):
        for n in range(count):
            self.manager.tick()
            events, self.manager.mob_events = self.manager.mob_events, []
            self.bites += [event[1:] for event in events if event[0] == "bite"]
            self.events = events
            if until():
                return n
        return None

    def test_a_wild_wolf_hunts_sheep_and_gives_them_up_after_a_while(self):
        sheep, hunter = self.server.mob("sheep", 8.5), self.wolf()
        self.assertIsNotNone(self.run_ticks(200, lambda: self.bites))
        self.assertEqual(self.bites[0], (hunter, sheep))
        self.assertGreater(hunter.anger_ticks, 0)
        hunter.anger_ticks = 1
        self.run_ticks(1)
        self.assertEqual((hunter.prey, hunter.angry_at), (None, None))

    def test_a_dog_leaves_sheep_alone_but_not_skeletons(self):
        owner = self.player(0.5, 3.5)
        self.server.mob("sheep", 6.5)
        dog = self.dog(owner)
        self.assertIsNone(self.run_ticks(200, lambda: dog.prey is not None))
        bones = self.server.mob("skeleton", 7.5, 4.5)
        self.assertIsNotNone(self.run_ticks(200, lambda: dog.prey is bones))

    def test_skeletons_run_from_wolves(self):
        bones = self.server.mob("skeleton", 5.5)
        self.wolf(attack_cooldown=10 ** 6)
        self.assertIsNotNone(self.run_ticks(60, lambda: bones.flees_from is not None))

    def test_who_hits_a_wild_wolf_has_the_pack_against_them(self):
        conn = self.player(5.5, 0.5)
        pack = [self.wolf(0.5, z) for z in (0.5, 3.5, 6.5)]
        far = self.wolf(40.5)
        wolf.hurt(pack[0], self.server, conn)
        self.assertEqual([one.prey for one in pack + [far]], [conn] * 3 + [None])
        self.assertIsNotNone(self.run_ticks(100, lambda: self.bites))
        conn._dead = True                                       # it forgives the dead
        conn.health = 0.0
        self.run_ticks(2)
        self.assertEqual({(one.prey, one.anger_ticks) for one in pack}, {(None, 0)})

    def test_anger_outlasts_the_sight_of_the_player(self):
        conn = self.player(5.5, 0.5)
        one = self.wolf()
        wolf.hurt(one, self.server, conn)
        self.run_ticks(1)
        conn.x = 100.5
        self.run_ticks(1)
        self.assertIsNone(one.prey)
        self.assertGreater(one.anger_ticks, 300)
        conn.x = one.x + 6.0
        self.assertIsNotNone(self.run_ticks(100, lambda: one.prey is conn))

    def test_dogs_fight_for_their_owner(self):
        owner, enemy = self.player(0.5, 3.5), self.server.mob("zombie", 6.5)
        dog, sitting = self.dog(owner), self.dog(owner, 2.5)
        sitting.sitting = True
        self.run_ticks(1)
        wolf.owner_hurt(self.server, owner, enemy)
        self.assertEqual((dog.prey, sitting.prey), (enemy, None))
        other = self.server.mob("zombie", 7.5)
        wolf.owner_fights(self.server, owner, other)            # less important
        self.assertIs(dog.prey, enemy)
        dog.prey, dog.prey_why = None, 99
        creeper = self.server.mob("creeper", 7.5)
        wolf.owner_fights(self.server, owner, creeper)
        self.assertIsNone(dog.prey)
        wolf.owner_fights(self.server, owner, sitting)          # its own dog
        self.assertIsNone(dog.prey)
        self.server.config["pvp"] = False
        someone = self.player(5.5, 3.5, number=2, name="Alex")
        wolf.owner_fights(self.server, owner, someone)
        self.assertIsNone(dog.prey)
        self.server.config["pvp"] = True
        wolf.owner_fights(self.server, owner, someone)
        self.assertIs(dog.prey, someone)

    def test_an_attack_by_the_owner_makes_it_stand_up_but_not_fight_back(self):
        owner = self.player(0.5, 3.5)
        dog = self.dog(owner)
        dog.sitting = True
        wolf.hurt(dog, self.server, owner)
        self.assertEqual((dog.sitting, dog.prey), (False, None))

    def test_a_dog_follows_and_appears_beside_a_distant_owner(self):
        owner = self.player(11.0, 0.5)
        dog = self.dog(owner)
        self.assertIsNotNone(self.run_ticks(200, lambda: dog.x > 8.0))
        owner.x = 60.5
        self.assertIsNotNone(self.run_ticks(20, lambda: dog.x > 50.0))
        self.assertLessEqual(max(abs(dog.x - owner.x), abs(dog.z - owner.z)), 3.6)
        self.assertEqual(dog.y, 64.0)
        dog.sitting, owner.x = True, 0.5
        self.assertIsNone(self.run_ticks(60, lambda: dog.x < 50.0))

    def test_rabbits_hop_away_from_players_but_come_for_carrots(self):
        conn = self.player(4.5, 0.5)
        one = self.server.mob("rabbit")
        heights = set()
        self.run_ticks(60, lambda: heights.add(one.y))
        self.assertGreater(abs(one.x - conn.x) + abs(one.z - conn.z), 9.0)
        self.assertGreater(max(heights), 64.2)
        hops = [n for n in range(40) if self.run_ticks(1) is None and ("status", one, 1) in self.events]
        self.assertTrue(hops or one.flees_from is None)
        conn.x, conn.z = one.x + 7.0, one.z
        stack = mock.Mock(item_id="minecraft:carrot", is_empty=False)
        conn.inventory_obj.get_slot = lambda n: stack
        self.assertIsNotNone(self.run_ticks(400, lambda: one.distance_squared_to(conn.x, conn.y, conn.z) < 7.0))

    def test_rabbits_get_up_a_block(self):
        self.server.fill((3, 64, -40), (60, 64, 40), "stone")
        one = self.server.mob("rabbit")
        from world.pathfinding import walk
        with mock.patch.dict("world.entities._OWN_AI", {"rabbit": lambda mob, server: (
                rabbit_step(mob), walk(mob, server, 6.5, 65.0, 0.5, 0.07), True)[-1]}):
            self.assertIsNotNone(self.run_ticks(600, lambda: one.y == 65.0 and one.x > 5.5))

    def test_a_rabbit_eats_ripe_carrots(self):
        self.server.blocks[5, 63, 0] = state("farmland")
        self.server.blocks[5, 64, 0] = state("carrots", age="7")
        one = self.server.mob("rabbit")
        one.raid_wait = 0
        self.assertIsNotNone(self.run_ticks(600, lambda: any(e[0] == "carrots" for e in self.events)))
        self.assertEqual((one.more_carrots, one.field), (40, None))
        self.server.gamerules["mobGriefing"] = False
        one.raid_wait = one.more_carrots = 0
        self.run_ticks(5)
        self.assertIsNone(one.field)


def rabbit_step(mob):
    if mob.on_ground and mob.airborne:
        mob.airborne, mob.hop_wait = False, 10


class Spawning(test_animals.Base):
    def test_coats_and_babies(self):
        class Rng(random.Random):
            pass
        with mock.patch("world.advancement_triggers.biome_at", lambda *a: "minecraft:snowy_taiga"):
            self.server.world_storage = object()
            group = {}
            pack = [self.mob("wolf") for _ in range(4)]
            for one in pack:
                spawning.finalize_spawn(one, Rng(1), group, self.server)
            self.assertEqual({(one.coat, one.age) for one in pack}, {("ashen", 0)})
            group = {}
            family = [self.mob("rabbit") for _ in range(3)]
            for one in family:
                spawning.finalize_spawn(one, Rng(1), group, self.server)
            self.assertEqual([one.age for one in family], [0, -24000, -24000])
            self.assertEqual(len({one.coat for one in family}), 1)
            self.assertIn(family[0].coat, ("white", "white_splotched"))

    def test_where_they_spawn(self):
        sand, podzol = state("sand"), state("podzol")
        self.assertTrue(spawning.can_spawn("passive", "rabbit", 0, 0, sand))
        self.assertFalse(spawning.can_spawn("passive", "cow", 0, 0, sand))
        self.assertTrue(spawning.can_spawn("passive", "wolf", 0, 0, podzol))
        self.assertFalse(spawning.can_spawn("passive", "rabbit", 0, 0, podzol))


del Plain
