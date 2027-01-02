"""Foxes (vanilla 1.21.1 Fox)."""

import asyncio
import random
import unittest
import uuid
from unittest import mock

from tests import test_animals
from tests.test_pathfinding import Server as Field, state
import world.block_behavior                         # before simple_interactions
from world import animals, fox, mob_equipment, polar_bear, rabbit, spawning, wolf
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.mob_equipment import MAIN

HIGH_NOON, MIDNIGHT = 6000, 18000


def held(mob):
    stack = mob_equipment.item(mob, MAIN)
    return None if stack is None else stack.item_id.removeprefix("minecraft:")


def give(mob, name):
    mob_equipment.set_item(mob, MAIN, ItemStack("minecraft:" + name, 1))


class Wild(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (wolf, rabbit, animals, fox, polar_bear):
            module._rng.seed(3)
        self.events, self.bites = [], []
        self.roof = False
        for name, value in (("_open_sky", lambda *at: not self.roof), ("_dark", lambda *at: False)):
            patch = mock.patch.object(fox, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fox(self, x=0.5, z=0.5, **values):
        one = self.server.mob("fox", x, z)
        one.invulnerable, one.fox.bush_wait, one.fox.sleep_wait = False, 10 ** 6, 0
        for key, value in values.items():
            setattr(one.fox if hasattr(one.fox, key) else one, key, value)
        return one

    def player(self, x, z, number=1, **values):
        conn = self.server.player(x, z)
        conn.uuid, conn.health, conn.sneaking = str(uuid.UUID(int=number)), 20.0, False
        for key, value in values.items():
            setattr(conn, key, value)
        return conn

    def item(self, name, x, z, count=1, delay=0):
        item = self.manager.create_item(x, 64.0, z, "minecraft:" + name, count)
        item.pickup_delay = delay
        return item

    def items(self):
        return sorted((e.metadata["item_name"].removeprefix("minecraft:"), e.metadata["count"]) for e in self.manager.of_kind("item"))

    def run_ticks(self, count, until=lambda: False):
        for n in range(count):
            self.manager.tick()
            new, self.manager.mob_events = self.manager.mob_events, []
            self.events += new
            self.bites += [event[1:] for event in new if event[0] == "bite"]
            asyncio.run(self.apply([event for event in new if event[0] == "fox"]))
            if until():
                return n
        return None

    async def apply(self, events):
        for _, mob, *values in events:
            await fox.run_event(mob, self.server, *values)

    def sounds(self):
        return [event[2].removeprefix("entity.fox.") for event in self.events if event[0] == "sound"]


class Hunting(Wild):
    def chase(self, **values):
        one, prey = self.fox(**values), self.server.mob("chicken", 12.5, 0.5)
        one.prey, one.prey_why, prey.ai_enabled = prey, wolf.HUNGRY, False
        return one, prey

    def test_it_creeps_up_crouches_and_pounces(self):
        one, prey = self.chase()
        self.assertIsNotNone(self.run_ticks(200, lambda: one.fox.crouching))
        self.assertLessEqual(one.distance_squared_to(prey.x, prey.y, prey.z), 36.0)
        self.assertEqual(one.own_data()[1][2], 4 | 8)
        self.assertEqual(self.run_ticks(40, lambda: one.fox.pouncing), 14)
        self.assertEqual(one.own_data()[1][2], 16)
        high = []
        self.run_ticks(60, lambda: high.append(one.y) or self.bites)
        self.assertGreater(max(high), 66.5)
        self.assertEqual(self.bites[0], (one, prey))
        self.run_ticks(60, lambda: not one.fox.pouncing)
        self.assertTrue(one.on_ground)
        self.assertFalse(one.airborne)

    def test_no_room_to_jump(self):
        self.server.fill((-3, 66, -3), (15, 66, 3), "stone")
        one, prey = self.chase()
        pounced = []
        self.run_ticks(200, lambda: pounced.append(one.fox.pouncing) or self.bites)
        self.assertFalse(any(pounced))
        self.assertIn("bite", self.sounds())

    def test_head_first_into_the_snow(self):
        self.server.fill((-2, 64, -2), (14, 64, 2), "snow")
        one, prey = self.chase()
        one.y = prey.y = 64.125
        self.run_ticks(200, lambda: one.fox.pouncing)
        prey.x, prey.z = 12.5, 8.5                          # it got away
        self.assertIsNotNone(self.run_ticks(60, lambda: one.fox.stuck))
        self.assertEqual((one.own_data()[1][2], one.prey), (64, None))
        self.assertEqual(self.run_ticks(60, lambda: not one.fox.stuck), 39)
        self.assertIn("crumbs", [event[2] for event in self.events if event[0] == "fox"])

    def test_it_finds_chickens_and_rabbits_but_no_cows(self):
        one = self.fox()
        cow = self.server.mob("cow", 4.5, 0.5)
        self.assertIsNone(self.run_ticks(100, lambda: one.prey))
        bunny = self.server.mob("rabbit", 9.5, 0.5)
        self.run_ticks(100, lambda: one.prey)
        self.assertIs(one.prey, bunny)
        self.assertTrue(cow.alive)

    def test_wolves_and_polar_bears_hunt_foxes(self):
        for kind in ("wolf", "polar_bear"):
            with self.subTest(kind):
                hunter, one = self.server.mob(kind, 0.5, 0.5), self.fox(9.5, 0.5)
                one.ai_enabled = False
                self.run_ticks(100, lambda: hunter.prey)
                self.assertIs(hunter.prey, one)
                hunter.alive = one.alive = False


class Shy(Wild):
    def test_it_runs_from_strangers_only(self):
        one = self.fox()
        player = self.player(8.5, 0.5)
        self.run_ticks(60)
        self.assertGreater(one.distance_squared_to(player.x, player.y, player.z), 100.0)
        for values in ({"sneaking": True}, {"gamemode": "creative"}):
            other = self.fox(8.5, 3.5)
            vars(player).update(sneaking=False, gamemode="survival")
            vars(player).update(values)
            self.run_ticks(20)
            self.assertLess(other.distance_squared_to(player.x, player.y, player.z), 10.0)
        vars(player).update(sneaking=False, gamemode="survival")
        friend = self.fox(8.5, 3.5, trusted=[uuid.UUID(int=1)])
        self.run_ticks(20)
        self.assertLess(friend.distance_squared_to(player.x, player.y, player.z), 10.0)

    def test_it_runs_from_wild_wolves(self):
        one, beast = self.fox(), self.server.mob("wolf", 5.5, 0.5)
        beast.ai_enabled = False
        self.run_ticks(50)
        self.assertGreater(one.distance_squared_to(beast.x, beast.y, beast.z), 64.0)
        calm = self.fox(5.5, 4.5)
        beast.tame = True
        self.run_ticks(50)
        self.assertLess(calm.distance_squared_to(beast.x, beast.y, beast.z), 17.0)

    def test_it_defends_its_friend(self):
        one, friend, enemy = self.fox(trusted=[uuid.UUID(int=1)]), self.player(3.5, 0.5), self.player(5.5, 0.5, 2)
        stranger = self.fox(0.5, 3.5)
        wolf.owner_hurt(self.server, friend, enemy)
        self.assertEqual((one.prey, one.own_data()[1][2], stranger.prey), (enemy, 128, None))
        self.run_ticks(60, lambda: self.bites)
        self.assertEqual(self.bites[0], (one, enemy))
        self.assertIn("aggro", self.sounds())
        enemy.health, enemy._dead = 0.0, True
        self.run_ticks(2)
        self.assertEqual((one.prey, one.fox.defending), (None, False))

    def test_not_against_another_friend(self):
        one, friend, other = self.fox(trusted=[uuid.UUID(int=1), uuid.UUID(int=2)]), self.player(3.5, 0.5), self.player(5.5, 0.5, 2)
        wolf.owner_hurt(self.server, friend, other)
        self.assertIsNone(one.prey)


class Resting(Wild):
    def test_it_sleeps_in_the_shade_by_day(self):
        one = self.fox()
        self.server.world_time = HIGH_NOON
        one.fox.shelter_wait = 10 ** 6
        self.run_ticks(40)
        self.assertFalse(one.fox.sleeping)
        self.roof = True
        self.assertIsNotNone(self.run_ticks(40, lambda: one.fox.sleeping))
        self.assertEqual(one.own_data()[1][2], 32)
        self.run_ticks(200)
        self.assertTrue(one.fox.sleeping)
        self.server.world_time = MIDNIGHT
        self.run_ticks(8)
        self.assertFalse(one.fox.sleeping)

    def test_what_wakes_it(self):
        self.server.world_time, self.roof = HIGH_NOON, True
        for what in ("player", "sneaking", "friend", "cow", "fox", "thunder", "hit"):
            with self.subTest(what):
                one = self.fox(sleeping=True, doing="sleep")
                player = self.player(5.5, 0.5, 2 if what == "friend" else 1) if what in ("player", "sneaking", "friend") else None
                one.fox.trusted = [uuid.UUID(int=2)]
                if what == "sneaking":
                    player.sneaking = True
                if what == "cow":
                    self.server.mob("cow", 5.5, 0.5).invulnerable = False
                if what == "fox":
                    self.fox(5.5, 0.5)
                if what == "hit":
                    one.panic_ticks = 40
                self.server.weather = "thunder" if what == "thunder" else "clear"
                self.run_ticks(5)
                self.assertEqual(one.fox.sleeping, what in ("sneaking", "friend", "fox"))
                self.server.weather = "clear"
                self.server.players.clear()
                for mob in self.manager.of_kind("mob"):
                    mob.alive = False

    def test_it_looks_for_shade(self):
        one = self.fox(shelter_wait=0)
        self.server.world_time = HIGH_NOON
        with mock.patch.object(fox, "_open_sky", lambda server, x, y, z: x < 6), \
                mock.patch.object(fox, "_dark", lambda server, x, y, z: y == 64):
            self.assertIsNotNone(self.run_ticks(600, lambda: one.x >= 6))

    def test_it_sits_and_looks_around(self):
        one = self.fox()
        self.assertIsNotNone(self.run_ticks(1000, lambda: one.fox.sitting))
        self.assertEqual(one.own_data()[1][2], 1)
        self.assertIn(self.run_ticks(500, lambda: not one.fox.sitting), range(150, 420))


class Mouth(Wild):
    def test_it_fetches_one_of_the_items(self):
        one = self.fox()
        self.item("stick", 5.5, 0.5, 3, 40)
        self.run_ticks(30)
        self.assertIsNone(held(one))
        self.run_ticks(100, lambda: held(one))
        self.assertEqual((held(one), one.drop_chances[MAIN], self.items()), ("stick", 2.0, [("stick", 2)]))

    def test_food_is_better_than_a_stick(self):
        one = self.fox()
        give(one, "stick")
        self.item("dirt", 0.5, 0.5)
        self.run_ticks(5)
        self.assertEqual(held(one), "stick")
        self.item("sweet_berries", 0.5, 0.5)
        self.run_ticks(2)
        self.assertEqual((held(one), self.items()), ("sweet_berries", [("dirt", 1), ("stick", 1)]))
        self.assertIn("spit", self.sounds())
        self.item("apple", 0.5, 0.5)
        self.run_ticks(5)
        self.assertEqual(held(one), "sweet_berries")

    def test_without_mob_griefing_it_takes_nothing(self):
        self.server.gamerules = {"mobGriefing": False}
        one = self.fox()
        self.item("stick", 0.5, 0.5)
        self.run_ticks(20)
        self.assertIsNone(held(one))

    def test_it_eats_after_half_a_minute(self):
        one, other = self.fox(), self.fox(20.5, 0.5)
        give(one, "golden_apple")
        give(other, "honey_bottle")
        self.assertEqual(self.run_ticks(700, lambda: held(one) is None), 600)
        self.assertIn("regeneration", one.effects)
        self.assertEqual(held(other), "glass_bottle")
        self.assertIn(("status", one, 45), self.events)

    def test_it_picks_ripe_berries(self):
        self.server.blocks[4, 64, 0] = state("sweet_berry_bush", age="3")
        one = self.fox(bush_wait=0)
        changes = []

        async def put(server, x, y, z, new):
            changes.append((x, y, z))
            self.server.blocks[x, y, z] = new
        with mock.patch("world.simple_interactions._set", put), \
                mock.patch("handlers.play.entities.broadcast_entity_spawn", mock.AsyncMock()):
            self.run_ticks(300, lambda: changes)
        self.assertEqual((changes, held(one)), ([(4, 64, 0)], "sweet_berries"))
        self.assertEqual(self.server.blocks[4, 64, 0], state("sweet_berry_bush", age="1"))
        (name, count), = self.items()
        self.assertEqual((name, count in (1, 2)), ("sweet_berries", True) if count != 3 else ("sweet_berries", False))

    def test_it_walks_through_bushes(self):
        from world.pathfinding import DAMAGE_OTHER, _Search, view_of
        self.assertEqual(_Search(view_of(self.server), self.fox()).costs[DAMAGE_OTHER], 0)


class Kept(test_animals.Base):
    def test_breeding_makes_a_friend(self):
        conn = self.player("sweet_berries", 4)
        pair = [self.mob("fox", x) for x in (1.5, 2.5)]
        pair[0].coat = pair[1].coat = "snow"
        for one in pair:
            one.ai_enabled = True
            self.click(conn, one)
            self.assertGreater(one.in_love, 0)
        animals.breed(*pair, self.server)
        child, = self.babies()
        self.assertEqual((child.coat, child.fox.trusted), ("snow", [uuid.UUID(conn.uuid)]))
        self.assertEqual(self.slot(conn), ("sweet_berries", 2))

    def test_the_child_from_an_egg_trusts_the_player(self):
        conn = self.player("fox_spawn_egg", 1)
        one = self.mob("fox")
        one.love_cause = uuid.UUID(int=77)
        self.click(conn, one)
        child, = self.babies()
        self.assertEqual(child.fox.trusted, [uuid.UUID(conn.uuid)])

    def test_nbt(self):
        one, copy = self.mob("fox"), self.mob("fox")
        one.coat, one.fox.trusted, one.fox.sleeping = "snow", [uuid.UUID(int=5), uuid.UUID(int=1 << 127)], True
        give(one, "emerald")
        tag = save(one)
        self.assertEqual((tag["Type"], tag["Sleeping"].value, tag["Crouching"].value, tag["CanPickUpLoot"].value),
                         ("snow", 1, 0, 1))
        load_mob(copy, tag)
        self.assertEqual((copy.coat, copy.fox.trusted, copy.fox.sleeping, held(copy)),
                         ("snow", one.fox.trusted, True, "emerald"))
        self.assertEqual(copy.own_data(), one.own_data())

    def test_it_trusts_two(self):
        one = self.mob("fox")
        for number in (1, 2, 3):
            fox.trust(one, uuid.UUID(int=number))
        self.assertEqual(one.fox.trusted, [uuid.UUID(int=1), uuid.UUID(int=3)])

    def test_it_always_drops_what_it_holds(self):
        from handlers.play.combat import damage_mob
        for age in (0, -100):
            one = self.mob("fox", age=age)
            give(one, "emerald")
            damage_mob(self.server, one, 100.0)
        self.assertEqual(self.items(), [("emerald", 1)] * 2)

    def test_where_and_how_they_spawn(self):
        for name in ("grass_block", "podzol", "coarse_dirt", "snow_block"):
            self.assertTrue(spawning.can_spawn("passive", "fox", 0, 0, state(name)), name)
        self.assertFalse(spawning.can_spawn("passive", "fox", 0, 0, state("stone")))
        group, rng = {}, random.Random(1)
        with mock.patch("world.advancement_triggers.biome_at", return_value="minecraft:snowy_taiga"), \
                mock.patch.object(self.server, "world_storage", object(), create=True):
            pack = [self.mob("fox") for _ in range(300)]
            for one in pack:
                animals.finalize_spawn(one, rng, group, self.server)
        self.assertEqual([one.age < 0 for one in pack[:4]], [False, False, True, True])
        self.assertEqual({one.coat for one in pack}, {"snow"})
        self.assertIn(sum(held(one) is not None for one in pack), range(40, 85))


if __name__ == "__main__":
    unittest.main()
