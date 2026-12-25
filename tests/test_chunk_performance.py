"""Chunks are encoded late and indexed once: nothing may get lost or go stale because of it."""

import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.rs_harness import S, World
from world import block_index, random_ticks, storage as storage_module
from world.editing import set_world_block
from world.rs.native import load_library
from world.storage import WorldStorage

STONE = S("stone")


def flat_chunk():
    chunk = [[[0] * 16 for _ in range(16)] for _ in range(384)]
    for z in range(16):
        chunk[100][z] = [STONE] * 16
    return chunk


class WriteBehindTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def open(self, **kwargs):
        return WorldStorage(self.folder, **kwargs)

    def test_many_changes_are_encoded_once(self):
        store = self.open()
        store.save_generated_chunk(0, 0, flat_chunk())
        store.flush()
        with patch.object(storage_module, "serialize_chunk", wraps=storage_module.serialize_chunk) as encode:
            for x in range(16):
                chunk = store.load_generated_chunk(0, 0)
                chunk[110][0][x] = STONE
                store.save_generated_chunk(0, 0, chunk)
            self.assertEqual(encode.call_count, 0)
            self.assertTrue(store.has_dirty_regions())
            store.flush()
            self.assertEqual(encode.call_count, 1)
        self.assertFalse(store.has_dirty_regions())
        self.assertEqual(self.open().load_generated_chunk(0, 0)[110][0], [STONE] * 16)

    def test_close_saves(self):
        store = self.open()
        store.save_generated_chunk(3, -2, flat_chunk())
        store.close()
        self.assertEqual(self.open().load_generated_chunk(3, -2), flat_chunk())

    def test_eviction_keeps_the_changes(self):
        store = self.open(decoded_cache_size=2)
        for cx in range(6):
            chunk = flat_chunk()
            chunk[120][1][cx] = STONE
            store.save_generated_chunk(cx, 0, chunk)
        self.assertLessEqual(len(store._decoded), 2)
        for cx in range(6):
            self.assertEqual(store.load_generated_chunk(cx, 0)[120][1][cx], STONE, cx)

    def test_an_evicted_chunk_is_not_handed_out_again(self):
        store = self.open(decoded_cache_size=1)
        store.save_generated_chunk(0, 0, flat_chunk())
        first = store.load_generated_chunk(0, 0)
        store.save_generated_chunk(1, 0, flat_chunk())
        again = store.load_generated_chunk(0, 0)
        self.assertIsNot(first, again)
        self.assertIs(store.load_generated_chunk(0, 0), again)

    def test_raw_data_is_current(self):
        store = self.open()
        store.save_generated_chunk(0, 0, flat_chunk())
        store.flush()
        store.load_generated_chunk(0, 0)[130][2][3] = STONE
        store.save_generated_chunk(0, 0, store.load_generated_chunk(0, 0))
        blocks = storage_module.deserialize_chunk_with_biomes(store.load_chunk(0, 0))[0]
        self.assertEqual(blocks[130][2][3], STONE)

    def test_biomes_survive_a_block_change(self):
        store = self.open()
        biomes = [[section % 3] * 64 for section in range(24)]
        store.save_generated_chunk(0, 0, flat_chunk(), biomes)
        sampler = SimpleNamespace(build_chunk_biome_sections=lambda *a: self.fail("biomes made again"))
        server = SimpleNamespace(world_storage=store, biome_sampler=sampler)
        set_world_block(server, 1, 70, 1, STONE)
        store.close()
        self.assertEqual(self.open().load_generated_chunk_with_biomes(0, 0)[1], biomes)


class IndexTests(unittest.TestCase):
    native = False

    def test_index_follows_every_kind_of_change(self):
        from world import daylight_detector, lightning, vibrations  # noqa: F401
        world = World(native=self.native)
        server = world.server
        storage = world.storage
        rng = random.Random(5)
        blocks = [S("air"), S("stone"), S("daylight_detector"), S("lightning_rod"), S("sculk_sensor"), S("wheat"),
                  S("sugar_cane"), S("redstone_block"), S("sticky_piston", facing="up"), S("cactus"),
                  S("observer", facing="up"), S("kelp"), S("water"), S("vine", north="true"), S("redstone_wire")]
        keys = [(0, 0), (-1, 0)]
        for cx, cz in keys:
            block_index.scan_chunk(server, cx, cz, storage.load_generated_chunk(cx, cz))
        flat = block_index.flat_chunks(server)
        flat(0, 0)
        for step in range(300):
            pos = rng.randint(-6, 6), rng.randint(64, 70), rng.randint(2, 9)
            set_world_block(server, *pos, rng.choice(blocks))
            server.redstone_engine.tick()
            if step % 50 == 49:
                for cx, cz in keys:
                    chunk = storage.load_generated_chunk(cx, cz)
                    self.assertEqual(block_index._cache(server)[(cx, cz)], block_index._scan(chunk))
                self.assertEqual(flat(0, 0), block_index.flatten(storage.load_generated_chunk(0, 0)))
        self.assertTrue(any(block_index._cache(server)[key][random_ticks._TICKING.key] for key in keys))

    def test_a_change_during_a_scan_discards_the_scan(self):
        world = World(native=False)
        chunk = world.storage.load_generated_chunk(0, 0)

        def scan(_):
            block_index.changed(world.server, [(1, 70, 1, STONE)])
            return {}
        with patch.object(block_index, "_scan", scan):
            block_index.scan_chunk(world.server, 0, 0, chunk)
        self.assertNotIn((0, 0), block_index._cache(world.server))


@unittest.skipIf(load_library() is None, "native engine not available")
class NativeIndexTests(IndexTests):
    native = True


class ChainTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_chain_never_waits(self):
        """PrimedTnt.tick explodes when the fuse ends, and TNT in the blast is primed for 10 to 29 ticks."""
        from network.server import MinecraftServer
        from world.entities import EntityManager
        world = World(native=False)
        server = world.server
        ids = iter(range(1, 10000))
        server.get_next_entity_id = lambda: next(ids)
        server._pending_entity_spawns, server._pending_explosions = [], []
        server.get_block_at = lambda x, y, z: world.storage.load_generated_chunk(x >> 4, z >> 4)[y + 64][z & 15][x & 15]
        server.get_online_players = lambda: []
        server.queue_explosion = lambda *args: server._pending_explosions.append(args)
        manager = server.entity_manager = EntityManager(server)
        self.addCleanup(manager.shutdown)
        for x in range(3, 8):
            for z in range(3, 8):
                set_world_block(server, x, 64, z, S("tnt"))
        manager.create_tnt(5.5, 65, 5.5, fuse=1)
        due, exploded = {}, 0
        for tick in range(1, 60):
            manager.tick()
            waiting = {args[4].entity_id for args in server._pending_explosions}
            self.assertEqual(waiting, {i for i, when in due.items() if when == tick} if tick > 1 else waiting)
            exploded += len(waiting)
            before = set(manager.entities)
            await MinecraftServer._process_world_effects(server)
            self.assertEqual(server._pending_explosions, [])
            for tnt in manager.of_kind("tnt"):
                if tnt.entity_id not in before:
                    self.assertIn(tnt.fuse, range(10, 30))
                    due[tnt.entity_id] = tick + tnt.fuse
        self.assertEqual(exploded, 26)
        self.assertEqual(manager.of_kind("tnt"), [])
        self.assertNotIn(S("tnt"), world.storage.load_generated_chunk(0, 0)[128][5])


if __name__ == "__main__":
    unittest.main()
