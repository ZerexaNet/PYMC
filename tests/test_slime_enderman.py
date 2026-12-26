"""Slimes, endermen and animals that run away when they are hurt."""

import asyncio
import math
import random
import types
import unittest
from collections import Counter
from itertools import count
from unittest import mock

from handlers.play.combat import damage_mob
from handlers.play.entities import build_mob_data
from world import enderman, slime
from world import spawning as sp
from world.blocks import AIR, STONE
from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
from world.entities import EntityManager
from world.entity_nbt import load_mob, save
from world.snbt import to_snbt


class Server:
    """A flat world of stone up to y=63 with a real entity manager."""

    def __init__(self, time=18000):
        self.chunk = [[[STONE if y < 128 else AIR] * 16 for _ in range(16)] for y in range(384)]
        self.world_storage = types.SimpleNamespace(load_generated_chunk=lambda cx, cz: self.chunk)
        self.world_time, self.weather, self.config = time, "clear", {"difficulty": "normal"}
        self.players, ids = [], count(1)
        self.get_next_entity_id = lambda: next(ids)
        self.gamerules = {}
        self._pending_entity_spawns = []
        with mock.patch("world.ai_native.NativeMobAiEngine", side_effect=OSError):
            self.entity_manager = EntityManager(self)

    def get_block_at(self, x, y, z):
        return self.chunk[y + 64][z & 15][x & 15] if -64 <= y < 320 else None

    def get_online_players(self):
        return self.players

    def player(self, x, z, yaw=0.0, pitch=0.0, name="Steve", helmet=None):
        stack = None if helmet is None else types.SimpleNamespace(is_empty=False, item_id=helmet)
        inventory = types.SimpleNamespace(get_slot=lambda n: stack if n == 39 else None,
                                          get_held_item_from_slot=lambda n: None)
        self.players.append(types.SimpleNamespace(
            username=name, x=x, y=64.0, z=z, yaw=yaw, pitch=pitch, gamemode="survival", inventory_obj=inventory,
            selected_hotbar_slot=0, tracked_entities=set(), uuid="0"))
        return self.players[-1]

    def mob(self, kind, x=0.5, z=0.5):
        mob = self.entity_manager.create_mob(x, 64.0, z, kind)
        mob.on_ground = True
        return mob

    def run(self, ticks):
        for _ in range(ticks):
            self.entity_manager.tick()


class SlimeTests(unittest.TestCase):

    def test_size_decides_the_values(self):
        for size in (1, 2, 4):
            mob = Server().mob("slime")
            slime.set_size(mob, size, True)
            self.assertEqual((mob.health, mob.max_health), (size * size, size * size))
            self.assertAlmostEqual(mob.profile["height"], 0.52 * size)
            self.assertEqual(mob.profile["attack_damage"], size)
            self.assertEqual(mob.profile["xp"], (size, size))
            self.assertEqual(mob.profile["attack_range"] > 0, size > 1)
            self.assertIn(bytes((16, 1, size)), build_mob_data(mob))

    def test_nbt(self):
        server = Server()
        mob = server.mob("slime")
        load_mob(mob, {"Pos": save(mob)["Pos"], "Size": 3})                 # like /summon with only the size
        self.assertEqual((mob.size, mob.health), (4, 16.0))
        again = server.mob("slime")
        load_mob(again, save(mob))
        self.assertEqual(to_snbt(save(again)), to_snbt(save(mob)))

    def test_jumps_towards_a_player(self):
        server = Server()
        server.player(10.5, 0.5)
        mob = server.mob("slime")
        slime.set_size(mob, 2, True)
        heights = []
        for _ in range(200):
            server.run(1)
            heights.append(mob.y)
        self.assertAlmostEqual(max(heights), 65.3, delta=0.1)
        self.assertGreater(mob.x, 3.0)
        self.assertAlmostEqual(mob.z, 0.5, delta=0.3)
        self.assertEqual(mob.target_username, "Steve")

    def test_dead_slimes_split(self):
        server = Server()
        numbers = Counter()
        for _ in range(60):
            mob = server.mob("slime")
            slime.set_size(mob, 4, True)
            before = {m.entity_id for m in server.entity_manager.of_kind("mob")}
            self.assertTrue(damage_mob(server, mob, 100.0))
            children = [m for m in server.entity_manager.of_kind("mob") if m.entity_id not in before]
            self.assertEqual({(m.size, m.health) for m in children}, {(2, 4.0)})
            self.assertTrue({m.entity_id for m in children} <= set(server._pending_entity_spawns))
            numbers[len(children)] += 1
        self.assertEqual(set(numbers), {2, 3, 4})
        small = server.mob("slime")
        left = len(server.entity_manager.of_kind("mob"))
        damage_mob(server, small, 100.0)
        self.assertEqual(len(server.entity_manager.of_kind("mob")), left - 1)

    def test_only_the_smallest_drop_slime_balls(self):
        from world.loot import LootContext, loot_tables
        rolls = lambda size: [loot_tables.roll("entities/slime", LootContext(slime_size=size)) for _ in range(40)]
        self.assertTrue(any(rolls(1)))
        self.assertFalse(any(rolls(2)))

    def test_slime_chunks(self):
        # one chunk in ten, and java.util.Random: new Random(0 ^ 987234911).nextInt(10) for chunk 0, 0
        share = sum(slime.is_slime_chunk(12345, x, z) for x in range(-50, 50) for z in range(-50, 50)) / 10000
        self.assertAlmostEqual(share, 0.1, delta=0.01)

    def test_where_they_spawn(self):
        rng = random.Random(1)

        def share(biome, y, light=0, moon=1.0, at=0):
            return sum(slime.may_spawn(12345, biome, at, y, 0, light, moon, rng) for _ in range(3000)) / 3000
        self.assertAlmostEqual(share("minecraft:swamp", 60), 0.5, delta=0.04)
        self.assertEqual(share("minecraft:swamp", 60, moon=0.0), 0.0)
        self.assertEqual(share("minecraft:swamp", 60, light=8), 0.0)
        self.assertEqual(share("minecraft:plains", 60), 0.0)
        chunk = next(x for x in range(200) if slime.is_slime_chunk(12345, x, 0))
        self.assertAlmostEqual(share("minecraft:plains", 20, light=15, at=chunk * 16), 0.1, delta=0.02)
        other = next(x for x in range(200) if not slime.is_slime_chunk(12345, x, 0))
        self.assertEqual(share("minecraft:plains", 20, at=other * 16), 0.0)

    def test_natural_sizes(self):
        rng, server, sizes = random.Random(5), Server(), Counter()
        for _ in range(300):
            mob = server.mob("slime")
            sp.finalize_spawn(mob, rng)
            sizes[mob.size] += 1
        self.assertEqual(set(sizes), {1, 2, 4})


class EndermanTests(unittest.TestCase):

    def test_ignores_players_who_look_elsewhere(self):
        server = Server()
        server.player(0.5, 10.5, yaw=0.0)           # looks to +z, away from the enderman
        mob = server.mob("enderman")
        server.run(100)
        self.assertIsNone(mob.target_username)
        self.assertFalse(mob.creepy)

    def looked_at(self, **player):
        server = Server()
        mob = server.mob("enderman")
        # 10 blocks away, up to its eyes
        pitch = -math.degrees(math.atan2(enderman.EYE_HEIGHT - enderman.PLAYER_EYES, 10.0))
        victim = server.player(0.5, 10.5, yaw=180.0, pitch=pitch, **player)
        return server, mob, victim

    def test_attacks_after_a_stare(self):
        server, mob, victim = self.looked_at()
        with mock.patch.object(enderman, "_attackable", return_value=True):
            for _ in range(8):
                mob.x, mob.z, mob.vx, mob.vz = 0.5, 0.5, 0.0, 0.0
                server.run(1)
        self.assertEqual(mob.target_username, "Steve")
        self.assertIn(b"\x11\x08\x01\x12\x08\x01", build_mob_data(mob))
        victim.yaw = 0.0                            # it comes once the player looks away
        server.run(60)
        self.assertLess(math.hypot(mob.x - victim.x, mob.z - victim.z), 2.0)

    def test_stands_still_while_watched(self):
        server, mob, victim = self.looked_at()
        enderman.set_target(mob, victim)
        x, z = mob.x, mob.z
        server.run(20)
        self.assertEqual((mob.x, mob.z), (x, z))

    def test_pumpkins_and_walls(self):
        server, mob, victim = self.looked_at(helmet="minecraft:carved_pumpkin")
        self.assertFalse(enderman.is_looking_at(victim, mob, server))
        server, mob, victim = self.looked_at()
        self.assertTrue(enderman.is_looking_at(victim, mob, server))
        for y in range(128, 132):
            server.chunk[y][5] = [STONE] * 16
        self.assertFalse(enderman.is_looking_at(victim, mob, server))

    def test_hit_back_and_forget_the_dead(self):
        server = Server()
        player = server.player(0.5, 2.5)
        mob = server.mob("enderman")
        damage_mob(server, mob, 3.0, source=player)
        self.assertEqual(mob.target_username, "Steve")
        player._dead = True
        server.run(1)
        self.assertIsNone(mob.target_username)
        self.assertFalse(mob.creepy)

    def test_teleports_to_a_place_where_it_fits(self):
        server = Server()
        water = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:water"]
        server.chunk[128] = [[water if x < 8 else AIR for x in range(16)] for _ in range(16)]
        mob = server.mob("enderman", x=12.5)
        moved = 0
        for _ in range(200):
            old = mob.x, mob.y, mob.z
            if enderman.teleport(mob, server):
                moved += 1
                self.assertEqual(mob.y, 64.0)
                self.assertGreaterEqual(math.floor(mob.x) & 15, 8)
                self.assertLessEqual(max(abs(mob.x - old[0]), abs(mob.z - old[2])), 32.0)
        self.assertGreater(moved, 20)
        self.assertEqual([e[0] for e in server.entity_manager.mob_events[:3]], ["sound", "sound", "moved"])

    def test_water_hurts(self):
        server = Server()
        server.chunk[128] = [[BLOCK_NAME_TO_DEFAULT_STATE["minecraft:water"]] * 16 for _ in range(16)]
        mob = server.mob("enderman")
        server.run(10)
        self.assertIn(("burn", mob, "minecraft:drown"), server.entity_manager.mob_events)

    def test_only_its_target_is_attacked(self):
        from network.server import MinecraftServer
        server = Server()
        near = server.player(1.0, 0.5)
        near.health = 20.0
        mob = server.mob("enderman")
        hit = mock.AsyncMock()
        server.metrics = None
        with mock.patch("handlers.play._damage_player", hit), mock.patch("world.monsters.after_hit"):
            asyncio.run(MinecraftServer._tick_entity_interactions(server))
            hit.assert_not_awaited()
            enderman.set_target(mob, near)
            asyncio.run(MinecraftServer._tick_entity_interactions(server))
            hit.assert_awaited_once()


class PanicTests(unittest.TestCase):

    def test_hurt_animals_run(self):
        for kind in ("pig", "cow", "sheep", "chicken"):
            server = Server()
            player = server.player(0.5, 2.0)
            mob = server.mob(kind)
            damage_mob(server, mob, 1.0, source=player)
            path, at = 0.0, (mob.x, mob.z)
            for _ in range(40):
                server.run(1)
                path += math.dist(at, (mob.x, mob.z))
                at = mob.x, mob.z
            self.assertGreater(path, 1.5, kind)
            server.run(150)
            self.assertIsNone(mob.panic_to)

    def test_knockback_is_kept(self):
        server = Server()
        mob = server.mob("pig")
        damage_mob(server, mob, 1.0)
        mob.vx, mob.vy, mob.on_ground = 0.4, 0.36, False
        server.run(1)
        self.assertAlmostEqual(mob.x, 0.9)


if __name__ == "__main__":
    unittest.main()
