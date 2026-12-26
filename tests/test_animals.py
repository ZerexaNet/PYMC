"""Breeding, baby animals, tempting and the clicks on animals (vanilla 1.21.1)."""

import struct
import uuid
from unittest import mock

from protocol.data_types import write_varint
from tests.test_food import METADATA, STATUS, Base as FoodBase
from world import animals
from world.entities import EntityManager, MobEntity
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.snbt import number

ANIMATION = 0x03


class Base(FoodBase):
    def setUp(self):
        super().setUp()
        self.ids = iter(range(100, 9999))
        self.server.get_next_entity_id = lambda: next(self.ids)
        with mock.patch("world.ai_native.NativeMobAiEngine", side_effect=OSError):
            self.server.entity_manager = self.manager = EntityManager(self.server)
        self.server._pending_entity_spawns, self.server._pending_explosions = [], []
        # no strolls or grazing by chance
        patch = mock.patch.object(animals._rng, "randrange", lambda n: n - 1)
        patch.start()
        self.addCleanup(patch.stop)

    def player(self, *args, **values):
        conn = super().player(*args, **values)
        conn.uuid = str(uuid.UUID(int=len(self.players)))
        conn.tracked_entities, conn.sneaking = set(), values.get("sneaking", False)
        return conn

    def mob(self, kind="cow", x=2.5, z=0.5, **values):
        mob = self.manager.create_mob(x, 64.0, z, kind)
        mob.on_ground, mob.wander_cooldown = True, 10 ** 6
        mob._rng.random = lambda: 0.5               # never looks around
        for key, value in values.items():
            animals.set_age(mob, value) if key == "age" else setattr(mob, key, value)
        for conn in self.players:
            conn.tracked_entities.add(mob.entity_id)
        return mob

    def tick(self, count=1):
        for _ in range(count):
            self.manager.tick()
            self.a.run(animals.run_events(self.server))

    def click(self, conn, mob, hand=0):
        from handlers.play.combat import _handle_interact
        self.a.run(_handle_interact(conn, write_varint(mob.entity_id) + write_varint(0) + write_varint(hand) + b"\0",
                                    self.server))

    def babies(self):
        return [m for m in self.manager.of_kind("mob") if m.age < 0]

    def items(self):
        return [(e.metadata["item_name"].split(":")[1], e.count) for e in self.manager.of_kind("item")]


class Breeding(Base):
    def test_each_species(self):
        for kind, food in (("cow", "wheat"), ("sheep", "wheat"), ("pig", "carrot"), ("pig", "potato"),
                           ("pig", "beetroot"), ("chicken", "wheat_seeds"), ("chicken", "torchflower_seeds")):
            with self.subTest(kind=kind, food=food):
                self.players.clear()
                self.manager.entities.clear()
                self.manager._by_kind.clear()
                conn = self.player(food, 5)
                conn.advancement_progress = None
                one, two = self.mob(kind, 2.0), self.mob(kind, 3.0)
                self.click(conn, one)
                self.click(conn, two)
                self.click(conn, two)                                       # already in love: keeps the item
                self.assertEqual(self.slot(conn), (food, 3))
                self.assertEqual((one.in_love, two.in_love), (600, 600))
                self.assertIn((ANIMATION, write_varint(conn.entity_id) + b"\0"), conn.sent)
                self.tick(59)
                self.assertEqual(self.babies(), [])
                self.assertIn((STATUS, struct.pack(">ib", one.entity_id, 18)), conn.sent)
                self.tick(1)
                child, = self.babies()
                self.assertEqual((child.mob_type, child.age), (kind, -24000))
                self.assertEqual({one.age, two.age}, {6000, 5999})          # two still ticked after the birth
                self.assertEqual((one.in_love, two.in_love), (0, 0))
                self.assertEqual([o.count for o in self.manager.of_kind("orb")], [7])
                self.assertIn(child.entity_id, self.server._pending_entity_spawns)
                self.click(conn, one)                                       # the cooldown
                self.assertEqual(one.in_love, 0)
                self.assertEqual(self.slot(conn), (food, 3))

    def test_no_partner(self):
        conn = self.player("wheat", 9)
        cow, baby = self.mob("cow"), self.mob("cow", 3.0, age=-5000)
        sheep, far = self.mob("sheep", 3.0), self.mob("cow", 12.5)
        far.in_love = 600
        self.click(conn, cow)
        self.click(conn, sheep)
        with mock.patch.object(self.server, "get_online_players", lambda: []):      # the wheat would bring them together
            self.tick(601)
        self.assertEqual((cow.in_love, sheep.in_love, self.babies()), (0, 0, [baby]))

    def test_partners_walk_to_each_other(self):
        self.mob(x=-3.5, in_love=600), self.mob(x=3.0, in_love=600)
        self.tick(300)
        self.assertEqual(len(self.babies()), 1)

    def test_no_experience_without_mob_loot(self):
        self.server.gamerules = {"doMobLoot": False}
        self.mob(x=2, in_love=600), self.mob(x=3, in_love=600)
        self.tick(60)
        self.assertEqual((len(self.babies()), self.manager.of_kind("orb")), (1, []))

    def test_damage_ends_love(self):
        from handlers.play.combat import damage_mob
        cow = self.mob(in_love=600)
        damage_mob(self.server, cow, 1.0)
        self.assertEqual(cow.in_love, 0)

    def test_lamb_colour(self):
        def child(a, b):
            return animals.offspring(self.mob("sheep", color=a), self.mob("sheep", color=b), self.server).color
        self.assertEqual(child("red", "yellow"), "orange")
        self.assertEqual(child("white", "black"), "gray")
        self.assertEqual(child("blue", "blue"), "blue")
        self.assertIn(child("green", "orange"), ("green", "orange"))

    def test_advancements(self):
        from world.advancement_triggers import _criteria
        _criteria("bred_animals")
        conn = self.player("wheat", 2)
        conn.advancement_progress = {}
        won = []
        with mock.patch("world.advancements.award", lambda c, key, criterion: won.append((key, criterion))):
            for x in (2.0, 3.0):
                self.click(conn, self.mob("cow", x))
            self.tick(60)
        self.assertEqual(sorted(won), [("husbandry/bred_all_animals", "minecraft:cow"),
                                       ("husbandry/breed_an_animal", "bred")])


class Growing(Base):
    def test_grows_up(self):
        cow = self.mob(age=-3)
        self.assertEqual(cow.profile["height"], 0.7)
        self.tick(3)
        self.assertEqual((cow.age, cow.profile["height"]), (0, 1.4))
        self.tick(5)
        self.assertEqual(cow.age, 0)

    def test_feeding_a_baby(self):
        conn = self.player("wheat", 2)
        calf = self.mob(age=-24000)
        self.click(conn, calf)
        self.assertEqual((calf.age, calf.forced_age, self.slot(conn)), (-24000 + 2400, 2400, ("wheat", 1)))
        animals.set_age(calf, -100)
        self.click(conn, calf)                                              # less than ten seconds: nothing gained
        self.assertEqual((calf.age, self.slot(conn)), (-100, None))
        self.tick(100)
        self.assertEqual(calf.age, 0)

    def test_baby_drops_nothing(self):
        from handlers.play.combat import damage_mob
        self.assertTrue(damage_mob(self.server, self.mob(age=-100), 99.0, self.player()))
        self.assertEqual((self.items(), self.manager.of_kind("orb")), ([], []))

    def test_clients_see_the_age(self):
        from handlers.play.entities import build_mob_data, sync_mob_state
        conn = self.player()
        cow = self.mob(age=-1)
        self.assertIn(bytes((16, 8, 1)), build_mob_data(cow))
        self.a.run(sync_mob_state(self.server))
        conn.sent.clear()
        self.tick(1)
        self.a.run(sync_mob_state(self.server))
        data = [p for pid, p in conn.sent if pid == METADATA]
        self.assertEqual(len(data), 1)
        self.assertIn(bytes((16, 8, 0)), data[0])

    def test_nbt(self):
        cause = uuid.UUID(int=5 << 100 | 3)
        cow = self.mob(age=-77, forced_age=40, love_cause=cause)
        again = MobEntity(1, 0, 0, 0, "cow")
        load_mob(again, save(cow))
        self.assertEqual((again.age, again.forced_age, again.in_love, again.love_cause, again.profile["height"]),
                         (-77, 40, 0, cause, 0.7))
        tag = save(self.mob("chicken", egg_time=1234))
        self.assertEqual((tag["EggLayTime"], number(tag["IsChickenJockey"])), (1234, 0))
        load_mob(again := MobEntity(2, 0, 0, 0, "chicken"), tag)
        self.assertEqual(again.egg_time, 1234)
        self.assertNotIn("Age", save(MobEntity(3, 0, 0, 0, "zombie")))

    def test_follows_a_parent(self):
        calf, _ = self.mob(x=-3.5, age=-9000), self.mob(x=4.0)
        self.tick(200)
        self.assertLess(abs(calf.x - 4.0), 3.01)
        self.assertGreater(calf.x, 0.9)


class Tempting(Base):
    def walk(self, kind, item, slot=0, **values):
        conn = self.player(item, slot=slot, **values)
        mob = self.mob(kind, 8.5)
        self.tick(150)
        self.players.remove(conn)
        return round(mob.x - conn.x, 1)

    def test_food_in_either_hand(self):
        self.assertLess(self.walk("cow", "wheat"), 2.6)
        self.assertLess(self.walk("cow", "wheat", slot=40), 2.6)
        self.assertLess(self.walk("pig", "carrot_on_a_stick"), 2.6)
        self.assertEqual(self.walk("cow", "carrot"), 8.0)
        self.assertEqual(self.walk("zombie", "wheat", gamemode="creative"), 8.0)

    def test_range(self):
        self.assertEqual(self.walk("cow", "wheat", gamemode="spectator"), 8.0)
        conn = self.player("wheat", sneaking=True)
        near, far = self.mob(x=8.4), self.mob(x=8.6)
        self.tick(20)
        self.assertLess(near.x, 8.0)
        self.assertEqual(far.x, 8.6)
        conn.sneaking = False
        self.tick(20)
        self.assertLess(far.x, 8.2)

    def test_rests_after_losing_interest(self):
        conn = self.player("wheat")
        cow = self.mob(x=8.5)
        self.tick(5)
        conn.inventory_obj.set_slot(0, None)
        self.tick(20)
        stopped = cow.x
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:wheat", 1))
        self.tick(79)
        self.assertAlmostEqual(cow.x, stopped, 2)
        self.tick(30)
        self.assertLess(cow.x, stopped - 0.5)


class Clicks(Base):
    def test_milk(self):
        conn = self.player("bucket")
        self.click(conn, self.mob(age=-9))
        self.assertEqual(self.slot(conn), ("bucket", 1))
        self.click(conn, self.mob())
        self.assertEqual(self.slot(conn), ("milk_bucket", 1))
        self.assertEqual(self.sounds, [("entity.cow.milk", conn)])

    def test_shear(self):
        conn = self.player("shears")
        sheep = self.mob("sheep", color="red")
        self.click(conn, self.mob("sheep", age=-9))
        self.assertEqual(self.items(), [])
        self.click(conn, sheep)
        self.click(conn, sheep)
        self.assertTrue(sheep.sheared)
        self.assertEqual(set(self.items()), {("red_wool", 1)})
        self.assertIn(len(self.items()), (1, 2, 3))
        self.assertEqual(conn.inventory_obj.get_slot(0).damage, 1)
        self.assertEqual(self.sounds, [("entity.sheep.shear", None)])

    def test_dye(self):
        conn = self.player("blue_dye", 3)
        sheep = self.mob("sheep")
        self.click(conn, sheep)
        self.click(conn, sheep)
        self.assertEqual((sheep.color, self.slot(conn)), ("blue", ("blue_dye", 2)))
        self.click(conn, self.mob("sheep", sheared=True))
        self.click(conn, self.mob("cow"))
        self.assertEqual(self.slot(conn), ("blue_dye", 2))

    def test_off_hand_creative_and_reach(self):
        conn = self.player("wheat", slot=40)
        cow = self.mob()
        self.click(conn, cow)
        self.assertEqual(cow.in_love, 0)
        self.click(conn, cow, hand=1)
        self.assertEqual((cow.in_love, self.slot(conn, 40)), (600, None))
        conn = self.player("wheat", gamemode="creative")
        self.click(conn, self.mob())
        self.assertEqual(self.slot(conn), ("wheat", 1))
        far = self.mob(x=7.5)
        self.click(conn, far)
        self.assertEqual(far.in_love, 0)

    def egg(self, conn, y=63, face=1):
        from handlers.play.blocks import _use_item_on
        self.a.run(_use_item_on(conn, self.server, 0, 1, y, 0, face))

    def test_spawn_eggs(self):
        conn = self.player("chicken_spawn_egg", 3)
        with mock.patch("handlers.play.blocks._is_spawn_protected", lambda *a: False):
            self.egg(conn)
            chicken, = self.manager.of_kind("mob")
            self.assertEqual((chicken.mob_type, chicken.x, chicken.y, chicken.z, chicken.age),
                             ("chicken", 1.5, 64.0, 0.5, 0))
            self.click(conn, chicken)
            self.assertEqual([m.mob_type for m in self.babies()], ["chicken"])
            self.click(conn, self.mob("cow"))
            self.assertEqual((len(self.babies()), self.slot(conn)), (1, ("chicken_spawn_egg", 1)))
            before = len(self.manager.of_kind("mob"))
            conn.inventory_obj.set_slot(0, ItemStack("minecraft:warden_spawn_egg", 1))      # not a mob of PyMC
            self.egg(conn)
            self.assertEqual((len(self.manager.of_kind("mob")), self.slot(conn)), (before, ("warden_spawn_egg", 1)))


class Chickens(Base):
    def test_lays_eggs(self):
        hen, chick = self.mob("chicken", egg_time=2), self.mob("chicken", 4.5, age=-9000, egg_time=2)
        self.tick(1)
        self.assertEqual(self.items(), [])
        self.tick(3)
        self.assertEqual(self.items(), [("egg", 1)])
        self.assertEqual((hen.egg_time, chick.egg_time), (11997, 2))
        self.assertEqual(self.sounds, [("entity.chicken.egg", None)])

    def test_falls_slowly(self):
        hen, cow = self.mob("chicken"), self.mob("cow", 4.5)
        hen.y = cow.y = 90.0
        self.tick(20)
        self.assertGreater(hen.y, 86.0)
        self.assertLess(cow.y, 76.0)


class Grazing(Base):
    def graze(self, sheep):
        with mock.patch.object(animals._rng, "randrange", lambda n: 0):
            self.tick(2)
        self.assertGreater(sheep.eat_ticks, 0)
        self.tick(40)

    def test_eats_the_grass_block(self):
        conn = self.player()
        self.a.put(self.server, 2, 63, 0, self.a.S("grass_block"))
        sheep = self.mob("sheep", sheared=True)
        self.graze(sheep)
        self.assertEqual(self.server.get_block_at(2, 63, 0), self.a.S("dirt"))
        self.assertFalse(sheep.sheared)
        self.assertIn((STATUS, struct.pack(">ib", sheep.entity_id, 10)), conn.sent)

    def test_lamb_eats_short_grass_and_grows(self):
        self.a.put(self.server, 2, 64, 0, self.a.S("short_grass"))
        lamb = self.mob("sheep", age=-5000)
        self.graze(lamb)
        self.assertEqual(self.server.get_block_at(2, 64, 0), 0)
        self.assertEqual(lamb.age, -5000 + 42 + 1200)

    def test_mob_griefing_off(self):
        self.server.gamerules = {"mobGriefing": False}
        self.a.put(self.server, 2, 63, 0, self.a.S("grass_block"))
        sheep = self.mob("sheep", sheared=True)
        self.graze(sheep)
        self.assertEqual(self.server.get_block_at(2, 63, 0), self.a.S("grass_block"))
        self.assertFalse(sheep.sheared)
