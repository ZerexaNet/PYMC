"""world/fluids.py against the vanilla 1.21.1 rules, on both redstone engines."""

import json
import os
import random
import tempfile
import unittest
from types import SimpleNamespace

from tests.rs_harness import S, MemoryStorage
from world.chunk_io import (PYMC_FLUIDS_TAG, STATE_ID_TO_BLOCK, fluids_unsettled, serialize_chunk)
from world.editing import set_world_block
from world.fluids import FLOWING_WATER, HORIZONTAL, OPPOSITE, WATER as WATER_FLUID, FluidSystem
from world.rs import RedstoneEngine
from world.rs.native import NativeRedstoneEngine, load_library

AIR, STONE, WATER, LAVA = 0, S("stone"), S("water"), S("lava")
FLOOR = 63


class FluidStorage(MemoryStorage):
    def __init__(self, world_dir="/nonexistent"):
        super().__init__(FLOOR)
        self.world_dir = world_dir
        self.unsettled_fluids = set()

    def fluids_checked(self, key):
        self.unsettled_fluids.discard(key)

    def peek_generated_chunk(self, cx, cz):
        return self.chunks.get((cx, cz))


class FluidCase(unittest.TestCase):
    engine = staticmethod(RedstoneEngine)

    def setUp(self):
        self.new_world()

    def new_world(self, world_dir="/nonexistent"):
        self.server = SimpleNamespace(world_storage=FluidStorage(world_dir), gamerules={}, config={},
                                      entity_manager=None, get_online_players=lambda: [])
        self.server.redstone_engine = self.engine(self.server)
        self.fluids = self.server.fluid_system = FluidSystem(self.server)

    def set(self, pos, state):
        set_world_block(self.server, *pos, state)

    def raw(self, pos, state):
        """Change a block without any update, like the terrain generator."""
        x, y, z = pos
        self.server.world_storage.load_generated_chunk(x >> 4, z >> 4)[y + 64][z & 15][x & 15] = state

    def get(self, *pos):
        return self.fluids.get(pos)

    def name(self, *pos):
        return STATE_ID_TO_BLOCK[self.get(*pos)][0][10:]

    def level(self, *pos):
        name, props = STATE_ID_TO_BLOCK[self.get(*pos)]
        return int(props["level"]) if name in ("minecraft:water", "minecraft:lava") else None

    def run_ticks(self, ticks):
        for _ in range(ticks):
            self.fluids.begin_tick()
            self.server.redstone_engine.tick()
            self.fluids.tick()

    def drops(self):
        return [STATE_ID_TO_BLOCK[p["state"]][0][10:] for kind, p in self.fluids.effects if kind == "drop"]


class FlowTests(FluidCase):
    def test_spreads_seven_blocks_one_every_five_ticks(self):
        self.set((8, 64, 8), WATER)
        self.run_ticks(4)
        self.assertEqual(self.name(9, 64, 8), "air")
        self.run_ticks(1)
        self.assertEqual(self.level(9, 64, 8), 1)
        self.assertEqual(self.name(10, 64, 8), "air")
        self.run_ticks(40)
        self.assertEqual([self.level(8 + d, 64, 8) for d in range(9)], [0, 1, 2, 3, 4, 5, 6, 7, None])
        self.assertFalse(self.fluids._heap)

    def test_falls_without_spreading_in_the_air(self):
        """The reported bug: every layer of the shaft spread sideways."""
        for x in range(4, 13):
            for z in range(4, 13):
                self.raw((x, 70, z), STONE)
                self.raw((x, 71, z), WATER)
        for y in range(70, 73):                         # walls around the pool
            for i in range(3, 14):
                for pos in ((3, y, i), (13, y, i), (i, y, 3), (i, y, 13)):
                    self.raw(pos, STONE)
        self.set((8, 70, 8), AIR)
        self.run_ticks(80)
        for y in range(65, 71):
            self.assertEqual(self.level(8, y, 8), 8, y)
            self.assertEqual([self.name(8 + dx, y, 8 + dz) for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))],
                             ["air" if y < 70 else "stone"] * 4, y)
        self.assertEqual(self.level(8, 64, 8), 8)
        self.assertEqual(self.level(9, 64, 8), 1)
        self.assertEqual(self.level(8, 71, 8), 0)       # the source stays

    def test_flows_to_the_nearest_drop_only(self):
        self.raw((11, 63, 8), AIR)
        self.set((8, 64, 8), WATER)
        self.run_ticks(5)
        self.assertEqual(self.level(9, 64, 8), 1)
        self.assertEqual([self.name(7, 64, 8), self.name(8, 64, 7), self.name(8, 64, 9)], ["air"] * 3)

    def test_drop_five_blocks_away_is_not_seen(self):
        self.raw((14, 63, 8), AIR)
        self.set((8, 64, 8), WATER)
        self.run_ticks(5)
        self.assertEqual([self.level(7, 64, 8), self.level(9, 64, 8)], [1, 1])

    def test_dries_up_without_its_source(self):
        self.set((8, 64, 8), WATER)
        self.run_ticks(60)
        self.set((8, 64, 8), AIR)
        self.run_ticks(100)
        self.assertEqual({self.name(x, 64, z) for x in range(0, 17) for z in range(0, 17)}, {"air"})

    def test_two_sources_make_a_third(self):
        for x in (7, 8, 9):
            for z in (7, 9):
                self.raw((x, 64, z), STONE)
        self.set((7, 64, 8), WATER)
        self.set((9, 64, 8), WATER)
        self.run_ticks(10)
        self.assertEqual(self.level(8, 64, 8), 0)

    def test_no_third_source_with_the_rule_off_or_over_air(self):
        for rule, below in ((False, STONE), (True, AIR)):
            with self.subTest(rule=rule):
                self.new_world()
                self.server.gamerules["waterSourceConversion"] = rule
                self.raw((8, 63, 8), below)
                self.set((7, 64, 8), WATER)
                self.set((9, 64, 8), WATER)
                self.run_ticks(10)
                self.assertEqual(self.level(8, 64, 8), 1)

    def test_pickup_of_a_block_beside_water_starts_the_flow(self):
        self.raw((8, 64, 8), WATER)
        for pos in ((7, 64, 8), (9, 64, 8), (8, 64, 7), (8, 64, 9)):
            self.raw(pos, STONE)
        self.set((9, 64, 8), AIR)
        self.run_ticks(5)
        self.assertEqual(self.level(9, 64, 8), 1)

    def test_water_washes_plants_and_torches_away_with_drops(self):
        self.raw((9, 64, 8), S("torch"))
        self.raw((7, 64, 8), S("oak_sign"))
        self.set((8, 64, 8), WATER)
        self.run_ticks(6)
        self.assertEqual(self.level(9, 64, 8), 1)
        self.assertEqual(self.name(7, 64, 8), "oak_sign")
        self.assertEqual(self.drops(), ["torch"])


def recursive_slope(fluids, pos, distance, back, state, fluid):
    """FlowingFluid.getSlopeDistance as vanilla writes it."""
    best = 1000
    for direction in HORIZONTAL:
        if direction == back:
            continue
        to = fluids._rel(pos, direction)
        to_state = fluids.get(to)
        if fluids._can_pass(state, direction, to_state, FLOWING_WATER, fluid):
            if fluids._hole_at(to, to_state, fluid, {}):
                return distance
            if distance < fluids._slope_distance(fluid):
                best = min(best, recursive_slope(fluids, to, distance + 1, OPPOSITE[direction], to_state, fluid))
    return best


class SlopeTests(FluidCase):
    def test_breadth_first_search_finds_the_vanilla_distance(self):
        rng = random.Random(7)
        found = set()
        slabs = [S("oak_slab", type="top", waterlogged="true"), S("oak_trapdoor", open="true", waterlogged="true")]
        for _ in range(150):
            for x in range(2, 15):
                for z in range(2, 15):
                    self.raw((x, 64, z), rng.choices([AIR, STONE, WATER, S("water", level="3"), rng.choice(slabs)],
                                                     [60, 25, 4, 8, 3])[0])
                    self.raw((x, 63, z), AIR if rng.random() < 0.04 else STONE)
            self.raw((8, 63, 8), STONE)                 # never called for a hole
            state = self.get(8, 64, 8)
            for back in HORIZONTAL:
                expected = recursive_slope(self.fluids, (8, 64, 8), 1, back, state, WATER_FLUID)
                self.assertEqual(self.fluids._slope((8, 64, 8), state, back, 4, WATER_FLUID, {}, {}), expected)
                found.add(expected)
        self.assertEqual(found, {1, 2, 3, 4, 1000})


class WaterloggedTests(FluidCase):
    def test_waterlogged_fence_leaks(self):
        self.raw((8, 64, 8), S("oak_fence", waterlogged="true"))
        self.set((8, 65, 8), STONE)
        self.run_ticks(5)
        self.assertEqual(self.level(9, 64, 8), 1)

    def test_full_faces_hold_the_water_back(self):
        self.raw((8, 70, 8), S("oak_slab", type="bottom", waterlogged="true"))
        self.set((8, 71, 8), STONE)
        self.run_ticks(5)
        self.assertEqual(self.name(8, 69, 8), "air")
        self.assertEqual(self.level(9, 70, 8), 1)

    def test_flowing_water_does_not_waterlog(self):
        self.raw((9, 64, 8), S("oak_slab", type="bottom"))
        self.set((8, 64, 8), WATER)
        self.run_ticks(20)
        self.assertEqual(self.get(9, 64, 8), S("oak_slab", type="bottom"))


class LavaTests(FluidCase):
    def test_spreads_three_blocks_every_thirty_ticks(self):
        self.set((8, 64, 8), LAVA)
        self.run_ticks(29)
        self.assertEqual(self.name(9, 64, 8), "air")
        self.run_ticks(1)
        self.assertEqual(self.level(9, 64, 8), 2)
        self.run_ticks(120)
        self.assertEqual([self.level(8 + d, 64, 8) for d in range(5)], [0, 2, 4, 6, None])

    def test_lava_hardens_beside_water(self):
        self.raw((8, 64, 8), LAVA)
        self.set((9, 64, 8), WATER)
        self.assertEqual(self.name(8, 64, 8), "obsidian")
        self.assertIn(("level_event", {"pos": (8, 64, 8), "event": 1501}), self.fluids.effects)
        self.raw((4, 64, 8), S("lava", level="2"))
        self.set((4, 64, 9), WATER)
        self.assertEqual(self.name(4, 64, 8), "cobblestone")

    def test_lava_falling_into_water_makes_stone(self):
        self.raw((8, 64, 8), WATER)
        self.set((8, 66, 8), LAVA)
        self.run_ticks(65)
        self.assertEqual(self.name(8, 64, 8), "stone")

    def test_basalt(self):
        self.raw((8, 63, 8), S("soul_soil"))
        self.raw((9, 64, 8), S("blue_ice"))
        self.set((8, 64, 8), LAVA)
        self.assertEqual(self.name(8, 64, 8), "basalt")


class NewChunkTests(FluidCase):
    def check(self, *chunks):
        self.server.world_storage.unsettled_fluids.update(chunks)
        self.run_ticks(100)

    def test_hanging_water_of_an_old_world_falls(self):
        for x in range(5, 12):
            for z in range(5, 12):
                self.raw((x, 80, z), S("water", level="3"))
        self.check((0, 0))
        self.assertEqual(self.name(8, 80, 8), "air")

    def test_generated_source_over_a_cave_flows(self):
        self.raw((8, 80, 8), WATER)
        self.check((0, 0))
        self.assertEqual([self.level(8, 80, 8), self.level(8, 79, 8), self.level(8, 64, 8)], [0, 8, 8])

    def test_chunk_border(self):
        self.raw((15, 64, 8), WATER)
        for pos in ((14, 64, 8), (15, 64, 7), (15, 64, 9)):
            self.raw(pos, STONE)
        self.raw((16, 64, 8), AIR)
        self.check((1, 0))
        self.assertEqual(self.level(16, 64, 8), 1)

    def test_enclosed_water_is_left_alone(self):
        for x in range(1, 15):
            for z in range(1, 15):
                self.raw((x, 63, z), WATER)
                self.raw((x, 62, z), STONE)
                self.raw((x, 64, z), STONE)
        chunk = self.server.world_storage.load_generated_chunk(0, 0)
        self.assertEqual(self.fluids._unstable_fluids(0, 0, chunk), [])

    def test_only_unchecked_pymc_chunks_are_marked(self):
        chunk = self.server.world_storage.load_generated_chunk(0, 0)
        self.assertTrue(fluids_unsettled(serialize_chunk(chunk, fluids_settled=False)))
        self.assertFalse(fluids_unsettled(serialize_chunk(chunk)))
        vanilla = serialize_chunk(chunk, fluids_settled=False).replace(b"PyMCStateOrder", b"SomethingElse0")
        self.assertFalse(fluids_unsettled(vanilla))
        self.assertIn(PYMC_FLUIDS_TAG.encode(), serialize_chunk(chunk))

    def test_storage_queues_new_chunks_and_remembers_checked_ones(self):
        from world.storage import WorldStorage
        with tempfile.TemporaryDirectory() as folder:
            chunk = MemoryStorage(FLOOR).load_generated_chunk(0, 0)
            storage = WorldStorage(folder)
            storage.save_generated_chunk(0, 0, chunk)
            self.assertEqual(storage.unsettled_fluids, {(0, 0)})
            storage.flush()
            storage.unsettled_fluids.clear()
            storage._decoded.clear(); storage._last_decoded = (None, None)
            storage.load_generated_chunk(0, 0)          # saved before it was checked
            self.assertEqual(storage.unsettled_fluids, {(0, 0)})
            storage.unsettled_fluids.clear()
            storage.save_generated_chunk(0, 0, chunk)
            storage.flush()
            storage._decoded.clear(); storage._last_decoded = (None, None)
            storage.load_generated_chunk(0, 0)
            self.assertEqual(storage.unsettled_fluids, set())
            storage.close()


class PersistenceTests(FluidCase):
    def test_pending_ticks_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            self.new_world(folder)
            self.set((8, 64, 8), WATER)
            self.run_ticks(3)
            self.fluids.save()
            with open(os.path.join(folder, FluidSystem.TICKS_FILE), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"ticks": [[8, 64, 8, "minecraft:water", 2]]})
            self.fluids = self.server.fluid_system = FluidSystem(self.server)
            self.run_ticks(1)
            self.assertEqual(self.name(9, 64, 8), "air")
            self.run_ticks(1)
            self.assertEqual(self.level(9, 64, 8), 1)


class RedstoneTests(FluidCase):
    def test_piston_opens_the_way(self):
        self.raw((8, 64, 8), WATER)
        for pos in ((7, 64, 8), (8, 64, 7), (8, 64, 9)):
            self.raw(pos, STONE)
        self.raw((9, 64, 8), STONE)
        self.raw((9, 65, 8), S("piston", facing="down"))
        self.raw((9, 63, 8), AIR)
        self.raw((9, 62, 8), AIR)
        self.raw((9, 61, 8), STONE)
        self.set((9, 66, 8), S("redstone_block"))
        self.run_ticks(30)
        self.assertEqual(self.name(9, 64, 8), "piston_head")
        self.set((9, 66, 8), AIR)                       # the head goes back, the block stays below
        self.run_ticks(30)
        self.assertEqual(self.level(9, 64, 8), 1)

    def test_water_breaks_redstone_and_the_circuit_reacts(self):
        self.raw((9, 64, 8), S("redstone_wire"))
        self.set((10, 64, 8), S("redstone_block"))
        self.set((9, 64, 7), S("redstone_lamp"))
        self.run_ticks(5)
        self.set((10, 64, 8), STONE)
        self.set((8, 64, 8), WATER)
        self.run_ticks(10)
        self.assertEqual(self.level(9, 64, 8), 1)
        self.assertEqual(self.drops(), ["redstone_wire"])


def _native(case):
    return unittest.skipIf(load_library() is None, "native engine not available")(
        type("Native" + case.__name__, (case,), {"engine": staticmethod(NativeRedstoneEngine),
                                                  "__module__": __name__}))


for _case in (FlowTests, WaterloggedTests, LavaTests, RedstoneTests):
    globals()["Native" + _case.__name__] = _native(_case)
del _case

if __name__ == "__main__":
    unittest.main()
