"""Mobs find their way around obstacles, and move with the real block shapes (vanilla 1.21.1)."""

import math
import types
import unittest
from itertools import count
from unittest import mock

from world import animals, hunting, mob_physics, pathfinding as pf
from world.blocks import AIR, STONE
from world.entities import EntityManager
from world.random_ticks import _with
from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE


def state(name, **props):
    found = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:" + name]
    return _with(found, **props) if props else found


class Server:
    """Stone up to y=63, and the blocks that a test sets."""

    def __init__(self):
        self.blocks, self.players, self.reads, ids = {}, [], 0, count(1)
        self.config, self.gamerules = {"difficulty": "normal"}, {}
        self.world_time, self.weather, self.world_storage = 18000, "clear", None
        self.get_next_entity_id = lambda: next(ids)
        self._pending_entity_spawns = []
        with mock.patch("world.ai_native.NativeMobAiEngine", side_effect=OSError):
            self.entity_manager = EntityManager(self)

    def get_block_at(self, x, y, z):
        self.reads += 1
        if not -64 <= y < 320:
            return None
        return self.blocks.get((x, y, z), STONE if y < 64 else AIR)

    def fill(self, a, b, block):
        block = state(block) if isinstance(block, str) else block
        for x in range(min(a[0], b[0]), max(a[0], b[0]) + 1):
            for y in range(min(a[1], b[1]), max(a[1], b[1]) + 1):
                for z in range(min(a[2], b[2]), max(a[2], b[2]) + 1):
                    self.blocks[x, y, z] = block

    def get_online_players(self):
        return self.players

    def player(self, x, z, y=64.0, name="Steve"):
        self.players.append(types.SimpleNamespace(
            username=name, x=x, y=y, z=z, yaw=0.0, pitch=0.0, gamemode="survival", selected_hotbar_slot=0, uuid="0",
            inventory_obj=types.SimpleNamespace(get_slot=lambda n: None), tracked_entities=set()))
        return self.players[-1]

    def mob(self, kind, x=0.5, z=0.5, y=64.0):
        mob = self.entity_manager.create_mob(x, y, z, kind)
        mob.on_ground, mob.wander_cooldown, mob.fire_ticks = True, 10 ** 6, -1
        mob.invulnerable = True
        return mob

    def run(self, ticks, until=None):
        for k in range(ticks):
            self.entity_manager.tick()
            self.entity_manager.mob_events.clear()
            if until is not None and until():
                return k
        return None


class Base(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.fill, self.mob = self.server.fill, self.server.mob

    def chase(self, kind="zombie", to=(8.5, 0.5), y=64.0, ticks=600, near=1.7, **at):
        """Ticks until a mob that knows of the player reaches it, or None"""
        player, mob = self.server.player(to[0], to[1], y), self.mob(kind, **at)
        hunting.hurt(mob, player)
        self.hunter = mob
        return self.server.run(ticks, lambda: mob.distance_squared_to(player.x, player.y, player.z) < near ** 2)

    def path(self, mob, x, y, z):
        found, self.server.entity_manager.path_view = None, None
        while found is None:                        # it may take some ticks
            self.server.entity_manager.tick_stamp += 1
            found = pf.plan(mob, self.server, x, y, z)
        return found, [(math.floor(p[0]), p[1], math.floor(p[2])) for p in mob.nav.points]


class Obstacles(Base):
    def test_straight_without_a_search(self):
        mob = self.mob("zombie")
        self.assertEqual(self.path(mob, 8.25, 64.0, 0.75), (True, [(8, 64.0, 0)]))

    def test_around_a_wall(self):
        self.fill((4, 64, -3), (4, 66, 6), "stone")
        self.assertIsNotNone(self.chase())

    def test_out_of_a_dead_end(self):
        self.fill((4, 64, -3), (4, 66, 3), "stone")
        self.fill((0, 64, 3), (4, 66, 3), "stone")
        self.fill((0, 64, -3), (4, 66, -3), "stone")
        self.assertIsNotNone(self.chase())

    def test_a_low_wall_is_jumped_over_and_a_fence_is_not(self):
        self.fill((4, 64, -30), (4, 64, 30), "stone")
        self.assertIsNotNone(self.chase())
        self.setUp()
        self.fill((4, 64, -30), (4, 64, 30), state("oak_fence", north="true", south="true"))
        self.assertIsNone(self.chase())
        self.assertLess(self.hunter.x, 4.0)

    def test_every_mob_climbs_a_step(self):
        for kind in ("zombie", "creeper", "spider", "husk"):
            with self.subTest(kind=kind):
                self.setUp()
                self.fill((4, 64, -20), (12, 64, 20), "stone")
                self.fill((6, 65, -20), (12, 65, 20), "stone")
                self.assertIsNotNone(self.chase(kind, y=66.0))

    def test_slabs_and_stairs_need_no_jump(self):
        self.fill((3, 64, -20), (3, 64, 20), state("stone_slab", type="bottom"))
        self.fill((4, 64, -20), (12, 64, 20), "stone")
        self.fill((5, 65, -20), (5, 65, 20), state("oak_stairs", facing="east", half="bottom"))
        self.fill((6, 65, -20), (12, 65, 20), "stone")
        with mock.patch.object(pf, "JUMP", 0.0):
            self.assertIsNotNone(self.chase(y=66.0))

    def test_doors(self):
        for is_open, arrives in (("true", True), ("false", False)):
            with self.subTest(open=is_open):
                self.setUp()
                self.fill((-3, 64, -3), (12, 67, 3), "stone")
                self.fill((-2, 64, -2), (11, 66, 2), AIR)
                self.fill((4, 64, -2), (4, 66, 2), "stone")
                for y, half in ((64, "lower"), (65, "upper")):
                    self.server.blocks[4, y, 0] = state("oak_door", open=is_open, half=half, facing="east")
                self.assertEqual(self.chase() is not None, arrives)

    def test_a_ravine(self):
        self.fill((4, 40, -4), (6, 63, 30), AIR)
        self.assertIsNotNone(self.chase())
        self.assertEqual(self.hunter.y, 64.0)
        self.setUp()
        self.fill((4, 40, -40), (6, 63, 40), AIR)
        self.assertIsNone(self.chase())
        self.assertEqual(self.hunter.y, 64.0)

    def test_drops_it_dares(self):
        self.fill((4, 61, -20), (20, 63, 20), AIR)
        self.assertIsNotNone(self.chase("zombie", to=(10.5, 0.5), y=61.0))
        cow = self.mob("cow")
        self.fill((4, 60, -20), (20, 63, 20), AIR)
        self.assertFalse(self.path(cow, 10.5, 60.0, 0.5)[0])

    def test_low_ceilings(self):
        self.fill((3, 65, -20), (6, 67, 20), "stone")
        self.assertFalse(self.path(self.mob("zombie"), 9.5, 64.0, 0.5)[0])
        self.assertTrue(self.path(self.mob("pig"), 9.5, 64.0, 0.5)[0])

    def test_wide_mobs_need_wide_gaps(self):
        self.fill((4, 64, -30), (4, 66, 30), "stone")
        self.fill((4, 64, 2), (4, 66, 2), AIR)
        self.assertTrue(self.path(self.mob("zombie"), 9.5, 64.0, 0.5)[0])
        self.assertFalse(self.path(self.mob("spider"), 9.5, 64.0, 0.5)[0])

    def test_dangers_are_avoided(self):
        for block, y in (("lava", 63), ("cactus", 64), ("magma_block", 63), ("fire", 64)):
            with self.subTest(block=block):
                self.setUp()
                self.fill((4, y, -1), (4, y, 1), block)
                found, way = self.path(self.mob("cow"), 8.5, 64.0, 0.5)
                self.assertTrue(found)
                self.assertFalse(any(x == 4 and -1 <= z <= 1 for x, _, z in way), way)

    def test_rails_stop_animals_outside(self):
        self.fill((4, 64, -30), (4, 64, 30), "rail")
        self.assertFalse(self.path(self.mob("cow"), 8.5, 64.0, 0.5)[0])

    def test_changed_blocks(self):
        player, mob = self.server.player(8.5, 0.5), self.mob("zombie")
        hunting.hurt(mob, player)
        self.server.run(20)
        self.fill((5, 64, -3), (5, 66, 3), "stone")
        self.assertIsNotNone(self.server.run(600, lambda: mob.distance_squared_to(player.x, 64.0, player.z) < 2.9))


class Water(Base):
    def setUp(self):
        super().setUp()
        self.fill((4, 61, -40), (7, 63, 40), "water")

    def test_animals_swim_and_get_out(self):
        pig, lowest = self.mob("pig"), 64.0
        for _ in range(900):
            self.server.entity_manager.tick_stamp += 1
            pf.walk(pig, self.server, 10.5, 64.0, 0.5, 0.055)
            mob_physics.move(pig, self.server)
            pig.age_ticks += 1
            lowest = min(lowest, pig.y)
        self.assertGreater(lowest, 62.5)
        self.assertAlmostEqual(pig.x, 10.5, delta=0.5)
        self.assertEqual(pig.y, 64.0)

    def test_zombies_sink(self):
        zombie = self.mob("zombie", x=5.5)
        self.server.run(120)
        self.assertEqual(zombie.y, 61.0)

    def test_endermen_do_not_go_in(self):
        self.assertFalse(self.path(self.mob("enderman"), 10.5, 64.0, 0.5)[0])


class Spiders(Base):
    def test_up_a_wall(self):
        self.fill((4, 64, -40), (12, 68, 40), "stone")
        self.assertIsNotNone(self.chase("spider", y=69.0, near=2.5))


class Targets(Base):
    def test_only_players_it_sees(self):
        self.fill((4, 64, -30), (4, 69, 30), "stone")
        self.server.player(8.5, 0.5)
        mob = self.mob("zombie")
        self.server.run(40)
        self.assertIsNone(mob.target_username)
        self.fill((4, 64, -2), (4, 66, 2), AIR)
        self.server.run(10)
        self.assertEqual(mob.target_username, "Steve")

    def test_forgets_after_three_seconds(self):
        player, mob = self.server.player(8.5, 0.5), self.mob("zombie")
        self.server.run(10)
        self.fill((4, 64, -30), (4, 69, 30), "stone")
        self.assertIsNotNone(self.server.run(90, lambda: mob.target_username is None))

    def test_a_skeleton_without_a_bow_comes_close_and_forgets(self):
        self.assertIsNotNone(self.chase("skeleton"))
        self.server.players[0].x = 12.5
        self.fill((int(self.hunter.x) + 2, 64, -30), (int(self.hunter.x) + 2, 69, 30), "stone")
        self.assertIsNotNone(self.server.run(320, lambda: self.hunter.target_username is None))


class Physics(Base):
    def drop(self, block, kind="pig", y=66.0):
        self.server.blocks[0, 64, 0] = block
        mob = self.mob(kind, y=y)
        mob.on_ground = False
        self.server.run(40)
        return mob.y

    def test_stands_on_the_real_height(self):
        for block, height in ((state("stone_slab", type="bottom"), 64.5), (state("oak_fence"), 65.5),
                              (state("white_carpet"), 64.0625), (state("torch"), 64.0), (state("snow", layers="5"), 64.5)):
            with self.subTest(block=block):
                self.setUp()
                self.assertAlmostEqual(self.drop(block), height)

    def test_falls_when_the_block_goes(self):
        mob = self.mob("pig")
        self.server.run(5)
        self.assertEqual(mob.y, 64.0)
        self.fill((0, 60, 0), (0, 63, 0), AIR)
        self.fill((-1, 60, -1), (1, 63, 1), AIR)
        self.server.run(40)
        self.assertEqual(mob.y, 60.0)

    def test_sides_stop_at_walls(self):
        self.fill((1, 64, -3), (1, 66, 3), "stone")
        mob = self.mob("pig")
        mob.vx, mob.vz = 0.3, 0.1
        mob_physics.move(mob, self.server)
        self.assertAlmostEqual(mob.x, 1 - 0.45)
        self.assertAlmostEqual(mob.z, 0.6)          # it slides along

    def test_out_of_a_wall(self):
        """Worlds from before have mobs that stand half in a wall."""
        self.fill((1, 64, -3), (1, 66, 3), "stone")
        mob = self.mob("pig", x=0.9)
        mob.vx = -0.1
        mob_physics.move(mob, self.server)
        self.assertAlmostEqual(mob.x, 0.8)

    def test_standing_costs_little(self):
        mob = self.mob("pig")
        self.server.run(3)
        self.server.reads = 0
        mob_physics.move(mob, self.server)
        self.assertEqual(self.server.reads, 2)


class Strolls(Base):
    def test_stays_on_its_plateau(self):
        self.fill((-8, 64, -8), (8, 70, 8), "stone")
        cow = self.mob("cow", y=71.0)
        for _ in range(30):
            cow.wander_cooldown = 0
            self.server.run(200, lambda: cow.target_x is None and cow.nav.done)
        self.assertEqual(cow.y, 71.0)
        self.assertGreater(abs(cow.x) + abs(cow.z), 0.9)

    def test_does_not_walk_into_walls(self):
        self.fill((-4, 64, -4), (4, 66, 4), "stone")
        self.fill((-3, 64, -3), (3, 66, 3), AIR)
        cow, pushed = self.mob("cow"), 0
        for _ in range(20):
            cow.wander_cooldown = 0
            for _ in range(100):
                self.server.run(1)
                pushed += cow.hit_wall
        self.assertLess(pushed, 40)

    def test_the_native_ai_strolls_along_the_path(self):
        self.fill((4, 64, -3), (4, 66, 3), "stone")
        cow = self.mob("cow")
        cow.target_x, cow.target_y, cow.target_z, cow.strolling = 8.5, 64.0, 0.5, True
        cow.tick_finish(self.server, True)
        self.assertGreater(len(cow.nav.points), 3)
        self.assertFalse(cow.strolling)


class Limits(Base):
    def test_one_tick_has_a_limit(self):
        self.fill((6, 64, -60), (6, 69, 60), "stone")
        player = self.server.player(12.5, 0.5)
        for k in range(40):
            hunting.hurt(self.mob("zombie", x=k % 5 + 0.5, z=k // 5 + 0.5), player)
        self.server.run(1)
        self.assertEqual(self.server.entity_manager.path_view.left, 0)
        self.server.run(150)
        mobs = self.server.entity_manager.of_kind("mob")
        self.assertTrue(all(mob.nav.goal is not None for mob in mobs if mob.target_username))

    def test_every_block_has_a_type(self):
        from world.chunk_io import STATE_ID_TO_BLOCK
        self.assertEqual(len(pf._types()), max(STATE_ID_TO_BLOCK) + 1)
        for name, kind in (("stone", pf.BLOCKED), ("water", pf.WATER), ("oak_fence", pf.FENCE), ("cactus", pf.DAMAGE_OTHER),
                           ("oak_trapdoor", pf.TRAPDOOR), ("magma_block", pf.DAMAGE_FIRE), ("short_grass", pf.OPEN)):
            self.assertEqual(pf.type_of(state(name)), kind, name)

    def test_panic_keeps_out_of_walls(self):
        self.fill((2, 64, -5), (2, 66, 5), "stone")
        cow = self.mob("cow")
        cow.panic_ticks = 40
        self.server.run(40)
        self.assertLess(cow.x, 2.0)
        self.assertGreater(math.hypot(cow.x - 0.5, cow.z - 0.5), 0.5)


if __name__ == "__main__":
    unittest.main()
