"""Cats and ocelots (vanilla 1.21.1 Cat, Ocelot)."""

import random
import unittest
import uuid
from unittest import mock

from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, cat, fleeing, hunting, spawning, wolf
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.snbt import number


class Handling(test_animals.Base):
    """The clicks, on the flat world of the animal tests"""

    def setUp(self):
        super().setUp()
        for module in (wolf, cat):
            patch = mock.patch.object(module._rng, "randrange", lambda *n: 0)
            patch.start()
            self.addCleanup(patch.stop)

    def pet(self, owner, **values):
        mob = self.mob("cat", **values)
        wolf.tame(mob, owner, self.server)
        return mob

    def test_fish_tames_it_one_time_in_three(self):
        conn = self.player("cod", 5)
        mob = self.mob("cat")
        with mock.patch.object(wolf._rng, "randrange", lambda n: 1):
            self.click(conn, mob)
        self.assertEqual((mob.tame, mob.persistent, self.slot(conn)), (False, True, ("cod", 4)))
        self.click(conn, mob)
        self.assertEqual((mob.tame, mob.sitting, mob.health, mob.max_health), (True, True, 10.0, 10.0))
        self.assertTrue(wolf.is_owner(mob, conn))

    def test_what_the_owner_can_do(self):
        owner, other = self.player(), self.player()
        mob = self.pet(owner)
        self.click(other, mob)
        self.assertFalse(mob.sitting)
        self.click(owner, mob)
        self.tick()
        self.assertTrue(mob.sitting and mob.sits)
        self.click(owner, mob)
        self.tick()
        self.assertFalse(mob.sitting or mob.sits)
        for who, color in ((other, "red"), (owner, "blue")):
            who.inventory_obj.set_slot(0, ItemStack("minecraft:blue_dye", 2))
            self.click(who, mob)
            self.assertEqual(mob.collar, color)
        self.assertEqual(self.slot(owner), ("blue_dye", 1))
        self.click(owner, mob)                      # the same colour again: it sits down
        self.assertTrue(mob.sitting)

    def test_fish_heals_first_and_then_it_falls_in_love(self):
        conn = self.player("salmon", 5)
        mob = self.pet(conn)
        mob.set_health(5.0)
        self.click(conn, mob)
        self.assertEqual((mob.health, mob.in_love), (7.0, 0))
        mob.set_health(10.0)
        self.click(conn, mob)
        self.assertEqual((mob.in_love, mob.sitting), (600, False))

    def test_kittens(self):
        conn = self.player("cod", 9)
        pair = [self.pet(conn, x=2.0 + k, coat=coat, collar=color)
                for k, (coat, color) in enumerate((("siamese", "lime"), ("jellie", "pink")))]
        for mob in pair:
            self.click(conn, mob)
        self.tick(90)
        child, = self.babies()
        self.assertIn(child.coat, ("siamese", "jellie"))
        self.assertIn(child.collar, ("lime", "pink"))
        self.assertEqual((child.tame, child.owner, child.max_health), (True, pair[0].owner, 10.0))
        self.assertFalse(wolf.can_mate(pair[0], self.mob("cat")))

    def test_ocelots_take_fish_only_when_it_lured_them(self):
        conn = self.player("cod", 5)
        mob = self.mob("ocelot")
        self.click(conn, mob)
        self.assertEqual((mob.cat.trusting, mob.in_love), (False, 600))     # like any other animal
        mob.in_love, mob.tempted = 0, conn
        with mock.patch.object(cat._rng, "randrange", lambda n: 1):
            self.click(conn, mob)
        self.assertEqual((mob.cat.trusting, mob.in_love), (False, 0))
        self.click(conn, mob)
        self.assertTrue(mob.cat.trusting)
        self.assertEqual(self.slot(conn), ("cod", 2))

    def test_entity_data(self):
        from handlers.play.entities import build_mob_data
        conn = self.player()
        mob = self.pet(conn, coat="jellie", collar="pink")
        data = build_mob_data(mob)
        self.assertTrue(data.endswith(b"\x11\x00\x04\x12\x0d\x01" + uuid.UUID(conn.uuid).bytes
                                      + b"\x13\x16\x09\x14\x08\x00\x15\x08\x00\x16\x01\x06\xff"))
        mob.cat.gait = cat.CROUCHES
        self.assertIn(b"\x06\x15\x05", build_mob_data(mob))
        mob.cat.gait = cat.SPRINTS
        self.assertIn(b"\x00\x00\x08", build_mob_data(mob))
        mob = self.mob("ocelot")
        mob.cat.trusting = True
        self.assertTrue(build_mob_data(mob).endswith(b"\x11\x08\x01\xff"))

    def test_nbt(self):
        conn = self.player()
        mob = self.pet(conn, coat="persian", collar="pink", sitting=True)
        tag = save(mob)
        self.assertEqual((tag["variant"], number(tag["CollarColor"]), number(tag["Sitting"])), ("minecraft:persian", 6, 1))
        load_mob(copy := self.mob("cat"), tag)
        self.assertEqual((copy.coat, copy.collar, copy.sitting, copy.tame, copy.owner),
                         ("persian", "pink", True, True, mob.owner))
        load_mob(copy, {"variant": "minecraft:ashen"})
        self.assertEqual(copy.coat, "persian")
        mob = self.mob("ocelot")
        mob.cat.trusting = True
        load_mob(copy := self.mob("ocelot"), save(mob))
        self.assertTrue(copy.cat.trusting)

    def test_a_sitting_cat_keeps_the_chest_shut(self):
        from world.block_behavior import ChestBehavior, container_manager
        conn = self.player()
        self.addCleanup(container_manager.remove_container, 2, 63, 0)
        mob = self.pet(conn)
        for sits, opened in ((True, False), (False, True)):
            mob.sits = sits
            conn.sent.clear()
            self.a.run(ChestBehavior.on_use(conn, self.server, 2, 63, 0, 1, 0))
            self.assertEqual(bool(conn.sent), opened)

    def test_the_catalogue_counts_the_coats(self):
        from world.advancement_triggers import _entity_is
        conn = self.player()
        mob = self.pet(conn, coat="calico")
        for kind, coat, fits in (("cat", "calico", True), ("cat", "tabby", False), ("wolf", "calico", False)):
            wanted = {"type_specific": {"type": "minecraft:" + kind, "variant": "minecraft:" + coat}}
            self.assertEqual(_entity_is(None, mob, wanted), fits)


class Living(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (cat, animals, wolf, fleeing):
            module._rng.seed(5)
        self.events = []

    def mob(self, kind="cat", x=0.5, z=0.5, **values):
        mob = self.server.mob(kind, x, z)
        mob.invulnerable = False
        for key, value in values.items():
            setattr(mob.cat if hasattr(mob.cat, key) else mob, key, value)
        return mob

    def player(self, x, z, item=None):
        conn = self.server.player(x, z)
        conn.uuid, conn.health, conn.sneaking = str(uuid.UUID(int=1)), 20.0, False
        conn.selected_hotbar_slot = 0
        conn.inventory_obj = mock.Mock(get_slot=lambda slot: ItemStack("minecraft:" + item, 1) if item and not slot else None)
        return conn

    def pet(self, conn, **values):
        return self.mob(tame=True, owner=uuid.UUID(conn.uuid), **values)

    def tick(self, count=1, until=None):
        for k in range(count):
            self.manager.tick()
            self.events += self.manager.mob_events
            self.manager.mob_events = []
            if until is not None and until():
                return k + 1
        return None if until is not None else count

    def test_wild_ones_run_from_players(self):
        conn = self.player(4.5, 0.5)
        for kind in cat.KINDS:
            with self.subTest(kind=kind):
                mob = self.mob(kind)
                self.assertIsNotNone(self.tick(10, lambda: mob.cat.gait == cat.SPRINTS))
                self.assertIsNotNone(self.tick(300, lambda: abs(mob.x - 4.5) + abs(mob.z - 0.5) > 14.0))
        conn.gamemode = "creative"
        mob = self.mob()
        self.tick(20)
        self.assertIsNone(mob.flees_from)

    def test_tame_and_trusting_ones_do_not(self):
        conn = self.player(4.5, 0.5)
        for mob in (self.pet(conn), self.mob("ocelot", trusting=True)):
            self.tick(20)
            self.assertIsNone(mob.flees_from)

    def test_fish_lures_it_until_the_player_moves(self):
        for kind in cat.KINDS:
            with self.subTest(kind=kind):
                self.server.players.clear()
                conn = self.player(8.5, 0.5, "cod")
                mob = self.mob(kind)
                with mock.patch.object(cat._rng, "randrange", lambda *n: 1):
                    self.assertIsNotNone(self.tick(400, lambda: mob.x > 5.9))
                    self.assertEqual(mob.cat.gait, cat.CROUCHES)
                    self.assertIs(mob.tempted, conn)
                    conn.x += 0.5
                    self.tick(2)
                self.assertFalse(mob.tempted)
                self.assertIsNotNone(self.tick(10, lambda: mob.flees_from is conn))

    def test_a_quick_turn_scares_it_and_a_slow_one_does_not(self):
        conn = self.player(4.5, 0.5, "cod")
        conn.yaw = 170.0
        mob = self.mob()
        with mock.patch.object(cat._rng, "randrange", lambda *n: 1):
            self.tick(4)
            for _ in range(8):
                conn.yaw += 4.0                     # past 180
                if conn.yaw > 180.0:
                    conn.yaw -= 360.0
                self.tick(2)
                self.assertIs(mob.tempted, conn)
            conn.yaw += 20.0
            self.tick(2)
        self.assertFalse(mob.tempted)

    def test_hunting(self):
        for kind, prey in cat.PREY.items():
            with self.subTest(kind=kind):
                self.events.clear()
                mob = self.mob(kind, attack_cooldown=0)
                other = self.mob(prey, 9.5, ai_enabled=False)
                self.assertIsNotNone(self.tick(100, lambda: mob.prey is other))
                self.assertIsNotNone(self.tick(600, lambda: any(e[:3] == ("bite", mob, other) for e in self.events)))
                self.assertLessEqual(mob.distance_squared_to(other.x, other.y, other.z), 1.44)
                mob.alive = other.alive = False
                self.manager.remove_entity(mob.entity_id)
                self.manager.remove_entity(other.entity_id)

    def test_tame_cats_do_not_hunt(self):
        conn = self.player(1.5, 0.5)
        mob = self.pet(conn)
        self.mob("rabbit", 4.5, ai_enabled=False)
        self.tick(200)
        self.assertIsNone(mob.prey)

    def test_it_follows_up_to_five_blocks(self):
        conn = self.player(11.5, 0.5)
        mob = self.pet(conn)
        self.assertIsNotNone(self.tick(200, lambda: mob.follows))
        self.assertIsNotNone(self.tick(400, lambda: not mob.follows))
        self.assertAlmostEqual(abs(mob.x - conn.x), 5.0, delta=0.4)

    def test_it_runs_when_it_is_hurt_and_sits_down_again(self):
        from world.monsters import was_hurt
        conn = self.player(1.5, 0.5)
        mob = self.pet(conn, sitting=True)
        self.tick(2)
        self.assertTrue(mob.sits)
        was_hurt(mob, self.server, conn)
        self.tick(5)
        self.assertFalse(mob.sits)
        self.assertIsNotNone(self.tick(300, lambda: mob.sits))

    def test_beds(self):
        conn = self.player(1.5, 0.5)
        mob = self.pet(conn)
        bed = state("red_bed", part="foot", facing="north", occupied="false")
        self.server.blocks[(0, 64, 3)] = bed        # CatLieOnBedGoal does not look at its own level
        self.assertFalse(cat._use_spot(mob, self.server, cat.BED))
        del self.server.blocks[(0, 64, 3)]
        self.server.fill((3, 64, 0), (5, 64, 0), "stone")
        self.server.fill((4, 65, 0), (5, 65, 0), "stone")
        place = 5, 66, 0
        self.server.blocks[place] = bed
        self.assertIsNotNone(self.tick(400, lambda: mob.cat.lying))
        self.assertEqual(mob.cat.spot, (cat.BED, place))
        self.assertFalse(mob.sits)
        self.tick(10)
        self.assertTrue(any(e[0] == "sound" and e[2] == "entity.cat.purr" for e in self.events))
        mob.sitting = True                          # its owner wants it to sit
        self.tick(2)
        self.assertEqual((mob.cat.lying, mob.sits), (False, True))
        mob.sitting = False
        mob.x, mob.y, mob.z = 0.5, 64.0, 0.5
        self.assertIsNotNone(self.tick(400, lambda: mob.cat.lying))
        del self.server.blocks[place]
        self.tick()
        self.assertFalse(mob.cat.lying)

    def test_chests_and_furnaces(self):
        from world.block_behavior import container_manager
        conn = self.player(1.5, 0.5)
        mob = self.pet(conn)
        place = (4, 64, 0)
        self.addCleanup(container_manager.remove_container, *place)
        for block, props, fits in (("furnace", {"lit": "false", "facing": "north"}, False),
                                   ("furnace", {"lit": "true", "facing": "north"}, True),
                                   ("trapped_chest", {"type": "single", "facing": "north", "waterlogged": "false"}, False),
                                   ("chest", {"type": "single", "facing": "north", "waterlogged": "false"}, True),
                                   ("red_bed", {"part": "head", "facing": "north", "occupied": "false"}, False)):
            self.server.blocks[place] = state(block, **props)
            self.assertEqual(cat._is_seat(self.server, *place), fits, block)
        self.server.blocks[place] = state("chest", type="single", facing="north", waterlogged="false")
        self.assertIsNotNone(self.tick(800, lambda: mob.sits))
        self.assertTrue(cat.sits_on_chest(self.server, *place))
        container_manager.get_or_create(*place, "chest").viewers.add(7)
        self.tick()
        self.assertFalse(mob.sits)

    def test_creepers_run_from_them(self):
        for kind in cat.KINDS:
            with self.subTest(kind=kind):
                self.mob(kind, 0.5, 0.5, ai_enabled=False)
                creeper = self.mob("creeper", 4.5, 0.5)
                self.assertIsNotNone(self.tick(200, lambda: abs(creeper.x - 0.5) + abs(creeper.z - 0.5) > 8.0))
                self.manager.remove_entity(creeper.entity_id)


class Spawning(unittest.TestCase):
    def test_coats(self):
        server = Field()
        for day, black in ((0, True), (4, False)):
            server.world_time = day * 24000
            coats = set()
            for _ in range(400):
                mob = server.mob("cat", 0.5, 0.5)
                spawning.finalize_spawn(mob, random.Random(len(coats) + _), {}, server)
                coats.add(mob.coat)
            self.assertEqual(coats, set(cat.COATS) if black else set(cat.COATS[:-1]))

    def test_where_ocelots_spawn(self):
        grass, leaves, stone = state("grass_block", snowy="false"), None, state("stone")
        from world.chunk_io import STATE_ID_TO_BLOCK
        leaves = next(s for s, (name, _) in STATE_ID_TO_BLOCK.items() if name == "minecraft:jungle_leaves")
        for category, ground, fits in (("hostile", grass, True), ("hostile", leaves, True), ("hostile", stone, False),
                                       ("passive", grass, False)):
            self.assertEqual(spawning.can_spawn(category, "ocelot", 0, 0, ground), fits)

    def test_strays_vanish_far_away(self):
        server = Field()
        server.next_entity_id = 1
        server.player(0.5, 0.5)
        mobs = {}
        for name, age, values in (("new", 0, {}), ("old", 2401, {}), ("tame", 2401, {"tame": True}),
                                  ("kept", 2401, {"persistent": True}), ("near", 2401, {"x": 10.5})):
            mob = mobs[name] = server.mob("cat", values.pop("x", 200.5), 0.5)
            mob.age_ticks = age
            for key, value in values.items():
                setattr(mob, key, value)
        trusting = mobs["trusting"] = server.mob("ocelot", 200.5, 0.5)
        trusting.age_ticks, trusting.cat.trusting = 2401, True
        spawning.run_despawning(server, spawning.DESPAWN_INTERVAL)
        manager = server.entity_manager
        self.assertEqual([name for name, mob in mobs.items() if manager.get_entity(mob.entity_id) is None], ["old"])


if __name__ == "__main__":
    unittest.main()
