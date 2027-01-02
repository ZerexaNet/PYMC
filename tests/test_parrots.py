"""Parrots, how they fly, and the shoulders of players (vanilla 1.21.1)."""

import random
import unittest
import uuid
from unittest import mock

from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, fleeing, flying, parrot, pathfinding, shoulders, spawning, wolf
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.snbt import number

METADATA = 0x58


class Handling(test_animals.Base):
    """The clicks and the packets, on the flat world of the animal tests"""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(parrot._rng, "randrange", lambda *n: n[0] - 1)        # nothing by chance
        patch.start()
        self.addCleanup(patch.stop)
        self.server._pending_entity_spawns = []

    def player(self, *args, **values):
        conn = super().player(*args, **values)
        conn.on_ground, conn.flying, conn.vehicle, conn.tracked_players = True, False, None, set()
        return conn

    def pet(self, owner, **values):
        mob = self.mob("parrot", **values)
        wolf.tame(mob, owner, self.server)
        return mob

    def shoulder_tick(self, count=1):
        for _ in range(count):
            self.server.entity_manager.tick_stamp += 1
            self.a.run(shoulders.tick(self.server))

    def parrots(self):
        return self.manager.of_kind("mob")

    def test_seeds_tame_it_one_time_in_ten(self):
        conn = self.player("wheat_seeds", 5)
        mob = self.mob("parrot")
        self.click(conn, mob)
        self.assertEqual((mob.tame, self.slot(conn)), (False, ("wheat_seeds", 4)))
        with mock.patch.object(parrot._rng, "randrange", lambda *n: 0):
            self.click(conn, mob)
        self.assertEqual((mob.tame, mob.sitting, mob.health, mob.max_health), (True, False, 6.0, 6.0))
        self.click(conn, mob)                       # tame ones do not eat: it sits down
        self.assertEqual((mob.sitting, self.slot(conn)), (True, ("wheat_seeds", 3)))

    def test_only_the_owner_makes_it_sit_and_only_on_the_ground(self):
        owner, other = self.player(), self.player()
        mob = self.pet(owner)
        self.click(other, mob)
        self.assertFalse(mob.sitting)
        mob.on_ground = False
        self.click(owner, mob)
        self.assertFalse(mob.sitting)
        mob.on_ground = True
        self.click(owner, mob)
        self.tick()
        self.assertTrue(mob.sitting and mob.sits)

    def test_cookies_kill_it(self):
        conn = self.player("cookie", 2)
        mob = self.pet(conn)
        self.click(conn, mob)
        self.assertEqual((mob.health, self.slot(conn)), (0.0, ("cookie", 1)))

    def test_it_does_not_breed(self):
        conn = self.player("parrot_spawn_egg", 2)
        mob = self.pet(conn)
        self.click(conn, mob)
        self.assertEqual(self.babies(), [])
        group = {}
        for _ in range(60):
            spawning.finalize_spawn(self.mob("parrot"), random.Random(_), group, self.server)
        self.assertEqual(self.babies(), [])
        self.assertEqual({m.coat for m in self.parrots() if m is not mob}, set(range(5)))

    def test_entity_data_and_nbt(self):
        from handlers.play.entities import build_mob_data
        conn = self.player()
        mob = self.pet(conn, coat=3, sitting=True)
        self.assertTrue(build_mob_data(mob).endswith(b"\x11\x00\x04\x12\x0d\x01" + uuid.UUID(conn.uuid).bytes + b"\x13\x01\x03\xff"))
        tag = save(mob)
        self.assertEqual((number(tag["Variant"]), number(tag["Sitting"])), (3, 1))
        load_mob(copy := self.mob("parrot"), tag)
        self.assertEqual((copy.coat, copy.sitting, copy.tame, copy.owner), (3, True, True, mob.owner))

    def test_on_and_off_the_shoulder(self):
        conn = self.player()
        pair = [self.pet(conn, coat=k, x=conn.x) for k in (1, 2)]
        names = [mob.uuid_value for mob in pair]
        conn.on_ground = False
        self.assertFalse(shoulders.put(conn, pair[0], self.server))
        conn.on_ground = True
        for mob in pair:
            self.assertTrue(shoulders.put(conn, mob, self.server))
            self.manager.remove_entity(mob.entity_id)
        self.assertFalse(shoulders.put(conn, self.mob("parrot"), self.server))      # both are taken
        self.manager.entities.clear()
        self.manager._by_kind.clear()
        conn.sent.clear()
        self.shoulder_tick()
        packet, = [payload for _, payload in conn.sent]
        self.assertIn(b"\x13\x10\x0a", packet)
        self.assertEqual(packet.count(b"minecraft:parrot"), 2)
        conn.on_ground, conn.y = False, conn.y - 0.6
        self.shoulder_tick(10)
        self.assertEqual(len(self.parrots()), 0)    # they stay for a second at least
        self.shoulder_tick(12)
        self.assertEqual([(m.coat, m.uuid_value, m.tame) for m in self.parrots()], [(1, names[0], True), (2, names[1], True)])
        self.assertEqual(self.server._pending_entity_spawns, [m.entity_id for m in self.parrots()])
        self.assertEqual(shoulders.of(conn), [None, None])
        self.assertTrue(conn.sent[-1][1].endswith(b"\x13\x10\x0a\x00\x14\x10\x0a\x00\xff"))

    def test_what_makes_them_leave(self):
        from handlers.play.players import build_player_metadata_payload
        for what in ("flying", "release", "nothing"):
            with self.subTest(what=what):
                conn = self.player()
                mob = self.pet(conn)
                shoulders.put(conn, mob, self.server)
                self.assertIn(b"minecraft:parrot", build_player_metadata_payload(conn))
                self.server.entity_manager.tick_stamp += 30
                if what == "flying":
                    conn.flying = True
                elif what == "release":
                    shoulders.release(conn, self.server)
                self.shoulder_tick()
                self.assertEqual(shoulders.of(conn) == [None, None], what != "nothing")
                self.assertEqual(b"minecraft:parrot" in build_player_metadata_payload(conn), what == "nothing")

    def test_they_are_saved_with_the_player(self):
        import tempfile
        from world.storage import WorldStorage
        conn = self.player()
        mob = self.pet(conn, coat=4)
        shoulders.put(conn, mob, self.server)
        with tempfile.TemporaryDirectory() as folder:
            try:
                storage = WorldStorage(folder)
            except TypeError:
                storage = WorldStorage(folder, 1)
            storage.save_player_data(conn.uuid, {"username": "Steve", "shoulders": conn.shoulders})
            state = storage.load_player_data(conn.uuid)
        self.assertIsNone(state["shoulders"][1])
        conn.shoulders, conn.shoulders_since = state["shoulders"], -100
        self.manager.entities.clear()
        self.manager._by_kind.clear()
        shoulders.release(conn, self.server)
        back, = self.parrots()
        self.assertEqual((back.coat, back.owner, back.uuid_value), (4, mob.owner, mob.uuid_value))


class Flying(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (parrot, flying, pathfinding, animals, wolf, fleeing):
            module._rng.seed(7)

    def mob(self, x=0.5, z=0.5, y=64.0, kind="parrot", **values):
        mob = self.server.mob(kind, x, z, y)
        mob.invulnerable = False
        for key, value in values.items():
            setattr(mob, key, value)
        return mob

    def player(self, x, z, y=64.0):
        conn = self.server.player(x, z, y)
        conn.uuid, conn.health, conn.on_ground = str(uuid.UUID(int=1)), 20.0, True
        return conn

    def tick(self, count=1, until=None):
        for k in range(count):
            self.manager.tick()
            self.manager.mob_events.clear()
            if until is not None and until():
                return k + 1
        return None if until is not None else count

    def fly(self, mob, place, ticks=600):
        """Where it is after it went there"""
        with mock.patch.object(parrot, "_wander", lambda *a: True), mock.patch.object(parrot, "_join", lambda *a: False):
            mob.flight.doing, mob.flight.to = "wander", place
            for _ in range(ticks):
                if mob.flight.to is not None and pathfinding.plan(mob, self.server, *place, 1) is not None:
                    mob.flight.to = None
                if mob.flight.to is None and not pathfinding.follow(mob, 0.1):
                    return mob.x, mob.y, mob.z
                self.tick()
        self.fail("never there")

    def test_it_sinks_slowly(self):
        mob = self.mob(y=74.0, on_ground=False)
        with mock.patch.object(parrot, "_wander", lambda *a: False):
            ticks = self.tick(400, lambda: mob.on_ground)
        self.assertEqual(mob.y, 64.0)
        self.assertAlmostEqual(ticks, 10.0 / 0.0962, delta=8)
        self.assertEqual(mob.health, 6.0)

    def test_up_and_over_a_wall(self):
        self.server.fill((4, 64, -6), (4, 65, 6), "stone")
        mob = self.mob()
        x, y, z = self.fly(mob, (8.5, 66.0, 0.5))
        self.assertLess(abs(x - 8.5) + abs(z - 0.5), 1.6)
        self.assertLess(abs(y - 66.0), 1.5)

    def test_through_a_hole_of_one_block(self):
        self.server.fill((4, 64, -30), (4, 90, 30), "stone")
        del self.server.blocks[(4, 67, 2)]
        mob = self.mob()
        x, _, _ = self.fly(mob, (7.5, 67.0, 2.5))
        self.assertGreater(x, 6.0)

    def test_fast_and_slow(self):
        mob = self.mob(y=70.0, on_ground=False)
        mob.nav.points, mob.nav.reached = [(60.5, 70.0, 0.5, 70.0, 0)], True
        with mock.patch.dict("world.entities._OWN_AI", parrot=lambda m, s: pathfinding.follow(m, 0.1)):
            self.tick(60)
            before = mob.x
            self.tick(20)
        self.assertAlmostEqual((mob.x - before) / 20, 0.4 * 0.02 * 0.98 / 0.09, places=2)
        self.assertAlmostEqual(mob.y, 70.0, delta=0.5)

    def test_it_lands_on_trees(self):
        self.server.fill((-4, 67, -4), (0, 67, 0), state("oak_leaves", distance="1", persistent="true", waterlogged="false"))
        mob = self.mob(-1.5, 1.5, 71.0, on_ground=False)
        self.assertEqual(parrot._perch(mob, self.server), (-3.5, 68.0, -1.5))
        with mock.patch.object(parrot._rng, "randrange", lambda *n: 0 if n[0] == 60 else 1), \
                mock.patch.object(parrot, "imitation", lambda *a: None):
            self.assertIsNotNone(self.tick(400, lambda: mob.on_ground and mob.y == 68.0))

    def test_wandering(self):
        mob = self.mob()
        seen = set()
        for _ in range(3000):
            self.tick()
            seen.add(mob.on_ground)
        self.assertEqual(seen, {True, False})
        self.assertGreater(abs(mob.x - 0.5) + abs(mob.z - 0.5), 1.0)
        self.assertLess(mob.y, 75.0)

    def test_it_follows_the_owner_onto_the_shoulder(self):
        conn = self.player(8.5, 0.5)
        mob = self.mob(tame=True, owner=uuid.UUID(conn.uuid))
        with mock.patch.object(parrot, "_wander", lambda *a: False):
            self.assertIsNotNone(self.tick(600, lambda: mob.follows))
            self.assertIsNotNone(self.tick(600, lambda: not mob.follows))
            self.assertLess(abs(mob.x - conn.x), 1.0)
            conn.x = mob.x
            self.assertIsNotNone(self.tick(200, lambda: not mob.alive))
        self.assertEqual(shoulders.of(conn)[0]["id"], "minecraft:parrot")
        self.assertNotIn(mob, self.manager.of_kind("mob"))

    def test_sitting_ones_stay(self):
        conn = self.player(0.5, 0.5)
        mob = self.mob(tame=True, owner=uuid.UUID(conn.uuid), sitting=True, age_ticks=200)
        self.tick(50)
        self.assertTrue(mob.alive and mob.sits)

    def test_it_stands_up_and_runs_when_hurt(self):
        from world.monsters import was_hurt
        conn = self.player(30.5, 0.5)
        mob = self.mob(tame=True, owner=uuid.UUID(conn.uuid), sitting=True)
        self.tick(3)
        was_hurt(mob, self.server, conn)
        self.assertFalse(mob.sitting)
        self.tick(30)
        self.assertGreater(abs(mob.x - 0.5) + abs(mob.z - 0.5), 0.5)

    def test_it_keeps_other_mobs_company(self):
        cow = self.mob(6.5, kind="cow", ai_enabled=False)
        mob = self.mob()
        with mock.patch.object(parrot, "_wander", lambda *a: False):
            self.assertIsNotNone(self.tick(300, lambda: mob.distance_squared_to(cow.x, cow.y, cow.z) <= 9.0))
            x = mob.x
            self.tick(100)
        self.assertLess(abs(mob.x - x), 1.0)

    def test_it_imitates_monsters(self):
        mob = self.mob()
        other = self.mob(12.5, kind="creeper", ai_enabled=False)
        self.tick()
        with mock.patch.object(parrot._rng, "randrange", lambda *n: 0):
            self.assertEqual(parrot.imitation(self.server, mob), "entity.parrot.imitate.creeper")
            other.x = 30.5
            self.assertIsNone(parrot.imitation(self.server, mob))

    def test_water(self):
        self.server.fill((-3, 62, -3), (3, 63, 3), state("water", level="0"))
        mob = self.mob(y=62.5)
        self.tick(100)
        self.assertGreater(mob.y, 62.9)

    def test_where_it_spawns(self):
        for name, fits in (("grass_block", True), ("oak_log", True), ("jungle_leaves", True), ("stone", False), ("sand", False)):
            self.assertEqual(spawning.can_spawn("passive", "parrot", 0, 0, state(name)), fits, name)


if __name__ == "__main__":
    unittest.main()
