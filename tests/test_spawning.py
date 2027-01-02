"""Natural spawning and despawning: the light and ground rules and the cycle."""

import math
import random
import types
import unittest
from collections import Counter

from world import spawning as sp
from world.blocks import AIR, GRASS_BLOCK, STONE
from world.entities import MobEntity
from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE


class RuleTests(unittest.TestCase):

    def test_monsters_need_block_light_zero_and_little_sky_light(self):
        def share(sky, block, darkness):
            rng = random.Random(1)
            return sum(sp.monster_light_ok(sky, block, darkness, rng) for _ in range(4000)) / 4000
        self.assertEqual(share(0, 0, 0), 1.0)                       # a cave
        self.assertEqual(share(0, 1, 0), 0.0)                       # next to a torch
        self.assertEqual(share(15, 0, 0), 0.0)                      # a day in the open
        self.assertAlmostEqual(share(15, 0, 11), 17 / 32 * 4 / 8, delta=0.03)      # a night in the open

    def test_ground(self):
        ok = lambda ground, kind="zombie", feet=AIR, head=AIR: sp.can_spawn("hostile", kind, feet, head, ground)
        self.assertTrue(ok(STONE))
        self.assertFalse(ok(STONE, kind="pig"))
        for name in ("glass", "oak_leaves", "bedrock", "glowstone", "stone_slab", "oak_fence", "air"):
            self.assertFalse(ok(BLOCK_NAME_TO_DEFAULT_STATE["minecraft:" + name]), name)
        self.assertFalse(ok(None))
        for name in ("water", "rail", "redstone_wire", "stone_pressure_plate", "powder_snow", "stone"):
            state = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:" + name]
            self.assertFalse(ok(STONE, feet=state), name)
            self.assertFalse(ok(STONE, head=state), name)
        self.assertTrue(ok(STONE, feet=BLOCK_NAME_TO_DEFAULT_STATE["minecraft:short_grass"]))

    def test_animals_need_grass(self):
        self.assertTrue(sp.can_spawn("passive", "pig", AIR, AIR, GRASS_BLOCK))
        self.assertFalse(sp.can_spawn("passive", "pig", AIR, AIR, STONE))

    def test_biomes_have_their_own_mobs(self):
        rng = random.Random(2)

        def kinds(category, biome):
            return Counter(pick[0] for pick in (sp.pick_spawn(category, biome, rng) for _ in range(5000)) if pick)
        desert = kinds("hostile", "minecraft:desert")
        self.assertAlmostEqual(desert["husk"] / 5000, 80 / 515, delta=0.02)
        self.assertGreater(desert["husk"], 3 * desert["zombie"])
        self.assertNotIn("husk", kinds("hostile", "minecraft:plains"))
        self.assertIn("stray", kinds("hostile", "minecraft:snowy_plains"))
        self.assertIn("bogged", kinds("hostile", "minecraft:swamp"))
        self.assertFalse(kinds("hostile", "minecraft:mushroom_fields"))
        self.assertEqual(kinds("passive", None).keys(), {"sheep", "pig", "chicken", "cow", "horse", "donkey"})

    def test_every_biome_has_an_entry(self):
        from world.biomes import BIOME_NAME_TO_ID
        self.assertEqual({"minecraft:" + name for name in sp._biome_table()}, set(BIOME_NAME_TO_ID))


class FlatWorld:
    """Stone below y=63, grass at y=63, air above; the same chunk everywhere."""

    def __init__(self):
        self.chunk = [[[STONE] * 16 for _ in range(16)] if y < 127 else
                      ([[GRASS_BLOCK] * 16 for _ in range(16)] if y == 127 else
                       [[AIR] * 16 for _ in range(16)])
                      for y in range(384)]

    def get_block_at(self, x, y, z):
        if y < -64 or y >= 320:
            return None
        if y < 63:
            return STONE
        return GRASS_BLOCK if y == 63 else AIR

    def load_generated_chunk(self, cx, cz):
        return self.chunk


class _Manager:
    def __init__(self):
        self.created = []
        self.removed = []
        self.mobs = []

    def of_kind(self, kind):
        return list(self.mobs) if kind == "mob" else []

    def create_mob(self, x, y, z, mob_type="pig"):
        mob = MobEntity(len(self.created) + 1000, x, y, z, mob_type)
        self.created.append(mob)
        self.mobs.append(mob)
        return mob

    def remove_entity(self, entity_id):
        self.removed.append(entity_id)
        self.mobs = [m for m in self.mobs if m.entity_id != entity_id]


def _server(world_time=6000, players=None, difficulty="easy"):
    world = FlatWorld()
    players = players if players is not None else [
        types.SimpleNamespace(x=0.5, y=64.0, z=0.5, gamemode="survival")]
    return types.SimpleNamespace(
        world_storage=world, get_block_at=world.get_block_at,
        get_online_players=lambda: players, world_time=world_time,
        config={"difficulty": difficulty, "spawn-monsters": True, "spawn-animals": True},
        entity_manager=_Manager(), next_entity_id=1,
    )


class CycleTests(unittest.TestCase):

    def run_cycles(self, server, cycles=30):
        for i in range(cycles):
            sp.run_spawning(server, sp.SPAWN_INTERVAL * (i + 1))

    def test_daytime_spawns_only_animals(self):
        server = _server(world_time=6000)
        self.run_cycles(server)
        kinds = {m.mob_type for m in server.entity_manager.created}
        self.assertTrue(kinds, "nothing spawned in daylight")
        self.assertTrue(kinds <= set(sp.PASSIVE), kinds)

    def test_night_spawns_hostile_mobs(self):
        server = _server(world_time=18000)
        self.run_cycles(server)
        kinds = {m.mob_type for m in server.entity_manager.created}
        self.assertTrue(kinds, "nothing spawned at night")
        self.assertTrue(kinds <= set(sp.HOSTILE) | set(sp.PASSIVE))
        self.assertTrue(kinds & set(sp.HOSTILE))

    def test_peaceful_has_no_hostile_mobs(self):
        server = _server(world_time=18000, difficulty="peaceful")
        self.run_cycles(server)
        self.assertFalse([m for m in server.entity_manager.created if m.mob_type in sp.HOSTILE])

    def test_nothing_spawns_within_24_blocks(self):
        server = _server(world_time=6000)
        self.run_cycles(server, cycles=40)
        for mob in server.entity_manager.created:
            self.assertGreaterEqual(((mob.x - 0.5) ** 2 + (mob.z - 0.5) ** 2) ** 0.5, sp.MIN_DISTANCE - 1)

    def test_caps_per_player(self):
        server = _server(world_time=6000)
        self.run_cycles(server, cycles=200)
        self.assertLessEqual(len(server.entity_manager.created), sp.PASSIVE_CAP)

    def test_the_cap_counts_the_area_not_the_players(self):
        players = [types.SimpleNamespace(x=0.5 + i, y=64.0, z=0.5, gamemode="survival") for i in range(4)]
        server = _server(world_time=6000, players=players)
        self.run_cycles(server, cycles=200)
        self.assertLessEqual(len(server.entity_manager.created), sp.PASSIVE_CAP)

    def test_persistent_mobs_do_not_fill_the_cap(self):
        server = _server(world_time=18000)
        for _ in range(sp.HOSTILE_CAP):
            server.entity_manager.create_mob(40.5, 64.0, 0.5, "zombie").persistent = True
        self.run_cycles(server)
        self.assertGreater(len(server.entity_manager.created), sp.HOSTILE_CAP)

    def test_mobs_come_in_groups(self):
        server = _server(world_time=6000)
        groups = []
        while len(groups) < 40:
            before = len(server.entity_manager.created)
            cycle = sp._Cycle(server, server.get_online_players(), sp._chunks_around(server.get_online_players()), 0, random.Random(len(groups) + before))
            if cycle.attempt("passive", sp._Caps(server, server.get_online_players(), 289), 3, 0):
                groups.append(server.entity_manager.created[before:])
            server.entity_manager.mobs.clear()
        self.assertTrue(any(len(group) > 1 for group in groups))
        for group in groups:
            self.assertLessEqual(len(group), sp.MAX_CLUSTER.get(group[0].mob_type, 4))
            self.assertLessEqual(max(math.dist((a.x, a.z), (group[0].x, group[0].z)) for a in group), 60)

    def test_monsters_spawn_in_a_cave_by_day(self):
        server = _server(world_time=6000)
        chunk = server.world_storage.chunk
        for y in range(20 + 64, 24 + 64):
            chunk[y] = [[AIR] * 16 for _ in range(16)]
        server.get_block_at = lambda x, y, z: chunk[y + 64][z & 15][x & 15] if -64 <= y < 320 else None
        server.config["spawn-animals"] = False
        self.run_cycles(server, cycles=60)
        created = server.entity_manager.created
        self.assertTrue(created)
        self.assertEqual({mob.y for mob in created}, {20})
        self.assertNotIn("husk", {mob.mob_type for mob in created})

    def test_not_near_the_world_spawn(self):
        server = _server(world_time=6000)
        server.spawn_position = (60, 64, 0)
        self.run_cycles(server, cycles=200)
        self.assertTrue(server.entity_manager.created)
        for mob in server.entity_manager.created:
            self.assertGreaterEqual(math.dist((mob.x, mob.y, mob.z), (60.5, 64.5, 0.5)), sp.MIN_DISTANCE - 1)

    def test_spawn_turned_off_by_config(self):
        server = _server(world_time=6000)
        server.config["spawn-animals"] = False
        self.run_cycles(server)
        self.assertEqual(server.entity_manager.created, [])


class DespawnTests(unittest.TestCase):

    def test_far_monsters_are_removed_the_others_kept(self):
        server = _server()
        manager = server.entity_manager
        far = manager.create_mob(500.0, 64.0, 500.0, mob_type="zombie")
        near = manager.create_mob(3.0, 64.0, 3.0, mob_type="zombie")
        animal = manager.create_mob(500.0, 64.0, 500.0, mob_type="pig")     # Animal.removeWhenFarAway
        persistent = manager.create_mob(500.0, 64.0, 500.0, mob_type="zombie")
        persistent.persistent = True
        sp.run_despawning(server, sp.DESPAWN_INTERVAL)
        self.assertIn(far.entity_id, manager.removed)
        for mob in (near, animal, persistent):
            self.assertNotIn(mob.entity_id, manager.removed)

    def test_peaceful_removes_monsters(self):
        server = _server(difficulty="peaceful")
        manager = server.entity_manager
        zombie, pig = (manager.create_mob(3.0, 64.0, 3.0, mob_type=kind) for kind in ("zombie", "pig"))
        zombie.persistent = True
        sp.run_despawning(server, sp.DESPAWN_INTERVAL)
        self.assertEqual(manager.removed, [zombie.entity_id])
        self.assertIn(pig, manager.mobs)

    def test_hostile_beyond_32_may_go_but_not_always(self):
        import random as _random
        removed_any = kept_any = False
        for seed in range(40):
            server = _server()
            server.entity_manager.create_mob(60.0, 64.0, 0.0, mob_type="zombie")
            sp.run_despawning(server, sp.DESPAWN_INTERVAL + seed * sp.DESPAWN_INTERVAL)
            if server.entity_manager.removed:
                removed_any = True
            else:
                kept_any = True
        self.assertTrue(removed_any and kept_any)


if __name__ == "__main__":
    unittest.main()
