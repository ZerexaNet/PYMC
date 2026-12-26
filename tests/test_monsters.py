"""Zombie and skeleton variants, baby zombies, daylight burning and the effects of hits."""

import asyncio
import random
import types
import unittest
from unittest import mock

from handlers.play.entities import build_mob_data
from world import mob_equipment, monsters
from world.blocks import AIR, STONE
from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
from world.effects import EffectContainer
from world.entities import MobEntity
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.loot import loot_tables
from world.snbt import to_snbt
from world.spawning import finalize_spawn

NEW = ("husk", "stray", "bogged", "zombie_villager")


class World:
    """Stone up to y=63."""

    def __init__(self, time=6000, weather="clear", difficulty="normal"):
        self.chunk = [[[STONE if y < 128 else AIR] * 16 for _ in range(16)] for y in range(384)]
        self.world_storage = types.SimpleNamespace(load_generated_chunk=lambda cx, cz: self.chunk)
        self.world_time, self.weather = time, weather
        self.config = {"difficulty": difficulty}
        self.entity_manager = types.SimpleNamespace(mob_events=[])

    def get_block_at(self, x, y, z):
        return self.chunk[y + 64][z & 15][x & 15] if -64 <= y < 320 else None

    def set(self, y, name):
        self.chunk[y + 64] = [[BLOCK_NAME_TO_DEFAULT_STATE["minecraft:" + name]] * 16 for _ in range(16)]

    def get_online_players(self):
        return []


def make(kind, y=64.0):
    return MobEntity(5, 0.5, y, 0.5, kind)


class KindTests(unittest.TestCase):

    def test_values(self):
        self.assertEqual({kind: make(kind).health for kind in NEW},
                         {"husk": 20.0, "stray": 20.0, "bogged": 16.0, "zombie_villager": 20.0})
        for kind in NEW:
            self.assertTrue(make(kind).undead)
            self.assertTrue(loot_tables.has("entities/" + kind))

    def test_saved_and_loaded(self):
        for kind in NEW:
            tag = save(make(kind))
            again = make(kind)
            load_mob(again, tag)
            self.assertEqual(to_snbt(save(again)), to_snbt(tag))
        self.assertEqual(save(make("zombie_villager"))["VillagerData"]["profession"], "minecraft:none")


class BabyTests(unittest.TestCase):

    def test_a_baby_is_small_fast_and_worth_more(self):
        zombie, baby = make("zombie"), make("zombie")
        monsters.set_baby(baby, True)
        self.assertAlmostEqual(baby.profile["height"], zombie.profile["height"] / 2)
        self.assertAlmostEqual(baby.profile["speed"], zombie.profile["speed"] * 1.5)
        self.assertEqual(baby.profile["xp"], (12, 12))
        self.assertIn(b"\x10\x08\x01", build_mob_data(baby))
        self.assertIn(b"\x10\x08\x00", build_mob_data(zombie))

    def test_only_zombies(self):
        creeper = make("creeper")
        monsters.set_baby(creeper, True)
        self.assertFalse(creeper.baby)

    def test_nbt(self):
        zombie = make("husk")
        load_mob(zombie, save(zombie) | {"IsBaby": 1})
        self.assertTrue(zombie.baby)
        self.assertEqual(save(zombie)["IsBaby"].value, 1)

    def test_one_group_in_twenty_and_the_whole_group(self):
        rng, groups = random.Random(3), 0
        for _ in range(2000):
            group = {}
            mobs = [make("zombie") for _ in range(3)]
            for mob in mobs:
                finalize_spawn(mob, rng, group)
            self.assertEqual(len({mob.baby for mob in mobs}), 1)
            groups += mobs[0].baby
        self.assertAlmostEqual(groups / 2000, 0.05, delta=0.015)

    def test_later_animals_of_a_group_may_be_babies(self):
        rng, babies = random.Random(4), [0, 0]
        for _ in range(2000):
            group = {}
            for i in range(2):
                cow = make("cow")
                finalize_spawn(cow, rng, group)
                babies[i] += cow.baby
        self.assertEqual(babies[0], 0)
        self.assertAlmostEqual(babies[1] / 2000, 0.05, delta=0.015)

    def test_native_ai_reply_uses_the_speed_of_the_mob(self):
        import struct
        from world.ai_native import RESPONSE_FORMAT, NativeMobAiEngine
        baby = make("zombie")
        monsters.set_baby(baby, True)
        chasing = struct.pack(RESPONSE_FORMAT, 1, 0.05, 0.02, 0.0, 0.0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0)
        NativeMobAiEngine._apply_response(baby, chasing, [types.SimpleNamespace(username="a")])
        self.assertAlmostEqual(baby.vx, 0.075)
        standing = struct.pack(RESPONSE_FORMAT, 1, 0.05, 0.02, 0.0, 0.0, 9, 0, 0, 0, 0.0, 0.0, 0.0, -1)
        NativeMobAiEngine._apply_response(baby, standing, [])
        self.assertAlmostEqual(baby.vx, 0.05)


class FireTests(unittest.TestCase):

    def burns(self, kind="zombie", ticks=1500, **world):
        change = world.pop("change", None)
        server = World(**world)
        if change:
            server.set(*change)
        mob = make(kind)
        for _ in range(ticks):
            monsters.tick(mob, server)
            if mob.fire_ticks > 0:
                return True
        return False

    def test_who_burns(self):
        for kind in ("zombie", "skeleton", "stray", "bogged", "zombie_villager"):
            self.assertTrue(self.burns(kind), kind)
        for kind in ("husk", "creeper", "spider"):
            self.assertFalse(self.burns(kind), kind)

    def test_when(self):
        self.assertFalse(self.burns(time=18000))
        self.assertFalse(self.burns(weather="rain"))
        self.assertFalse(self.burns(change=(100, "stone")))         # a roof
        self.assertFalse(self.burns(change=(100, "oak_leaves")))
        self.assertTrue(self.burns(change=(100, "glass")))
        self.assertFalse(self.burns(change=(64, "water")))

    def test_one_damage_per_second_until_it_is_wet(self):
        server, mob = World(time=18000), make("zombie")
        mob.fire_ticks = 160
        for _ in range(100):
            monsters.tick(mob, server)
        self.assertEqual(server.entity_manager.mob_events, [("burn", mob)] * 5)
        self.assertEqual(mob.fire_ticks, 60)
        server.set(64, "water")
        monsters.tick(mob, server)
        self.assertEqual(mob.fire_ticks, 0)

    def test_burn_hurts_and_the_client_is_told(self):
        mob, server = make("zombie"), World()
        sent = mock.AsyncMock()
        with mock.patch("handlers.play.combat._broadcast_entity_hurt", sent), \
                mock.patch("world.vibrations.post"):
            asyncio.run(monsters.burn(mob, server))
        self.assertEqual(mob.health, 19.0)
        self.assertEqual(sent.await_args.kwargs, {"damage_type": "minecraft:on_fire", "dead": False})
        self.assertEqual(build_mob_data(mob)[1:4], b"\x00\x00\x00")
        mob.fire_ticks = 20
        self.assertEqual(build_mob_data(mob)[1:4], b"\x00\x00\x01")

    def test_nbt(self):
        mob = make("zombie")
        load_mob(mob, save(mob) | {"Fire": 100})
        self.assertEqual(mob.fire_ticks, 100)
        self.assertEqual(save(mob)["Fire"].value, 100)


class HitTests(unittest.TestCase):

    def hit(self, kind, fire=0, held=None, **world):
        player = types.SimpleNamespace(effects=EffectContainer(), fire_ticks=0)
        mob = make(kind)
        mob.fire_ticks = fire
        if held:
            mob_equipment.set_item(mob, mob_equipment.MAIN, ItemStack("minecraft:" + held, 1))
        given = []

        async def apply(conn, instances):
            given.extend((e.effect, e.amplifier, e.duration) for e in instances)
        with mock.patch("handlers.play.effects.apply_effects", apply):
            asyncio.run(monsters.after_hit(mob, player, World(**world)))
        return given, player

    def test_effects(self):
        self.assertEqual(self.hit("husk")[0], [("hunger", 0, 140)])
        self.assertEqual(self.hit("husk", difficulty="hard")[0], [("hunger", 0, 280)])
        self.assertEqual(self.hit("husk", difficulty="easy")[0], [])        # 140 * int(0.75)
        self.assertEqual(self.hit("husk", held="iron_shovel")[0], [])       # Husk.doHurtTarget: only its bare hand
        self.assertEqual(self.hit("stray")[0], [])                          # its arrows do: test_arrows.py
        self.assertEqual(self.hit("zombie")[0], [])

    def test_a_burning_zombie_sets_fire(self):
        self.assertEqual(max(self.hit("zombie", fire=20, difficulty="hard")[1].fire_ticks for _ in range(60)), 80)
        self.assertEqual(max(self.hit("skeleton", fire=20)[1].fire_ticks for _ in range(60)), 0)

    def test_difficulty_grows_with_time(self):
        world = World(time=0)
        self.assertEqual(monsters.local_difficulty(world), 1.5)
        world.world_time = 72000 + 1440000
        self.assertGreater(monsters.local_difficulty(world), 2.0)
        world.config["difficulty"] = "peaceful"
        self.assertEqual(monsters.local_difficulty(world), 0.0)


if __name__ == "__main__":
    unittest.main()
