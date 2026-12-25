"""Random ticks: scheduling, crops, farmland, stems, redstone ore (batch 2a); sugar cane, cactus, bamboo (2a-2);
kelp, weeping / twisting / cave vines and vines (2a-3)."""

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


class _Rng:
    """randrange() returns the queued values (0 = "yes" for every 1-in-n roll);
    random() the queued floats, then 0.5."""

    def __init__(self, *values, floats=()):
        self.values = list(values)
        self.floats = list(floats)

    def randrange(self, n):
        return self.values.pop(0) if self.values else 0

    def random(self):
        return self.floats.pop(0) if self.floats else 0.5


class _Base(unittest.TestCase):
    native = False

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.server.gamerules = {"randomTickSpeed": 3}
        self.server.weather = "clear"
        from world import random_ticks
        self.rt = random_ticks
        self.level = random_ticks._Level(self.server, 0)

    def tearDown(self):
        from world.block_behavior import container_manager
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    def put(self, pos, name, **props):
        self.a.put(self.server, *pos, self.a.S(name, **props))

    def props(self, pos):
        return self.a.blocks_of[self.a.get(self.server, *pos)]

    def tick(self, pos, rng=None):
        state = self.a.get(self.server, *pos)
        ticker = self.rt.ticking_states().get(state)
        self.assertIsNotNone(ticker, self.props(pos))
        ticker(self.level, state, *pos, rng or _Rng())
        asyncio.run(self.rt.flush(self.server, self.level))
        self.level = self.rt._Level(self.server, 0)

    def crop(self, pos=(0, 64, 0), name="wheat", moisture=7, **props):
        self.put((pos[0], pos[1] - 1, pos[2]), "farmland", moisture=str(moisture))
        self.put(pos, name, **props)


class SchedulingTests(_Base):
    def test_lcg_matches_level_get_block_random_pos(self):
        # Level.getBlockRandomPos(0, 0, 0, 15) with randValue = 0, from the same code run in Java
        self.server._random_tick_lcg = 0
        got = [self.rt.block_random_pos(self.server, 0, 0, 0) for _ in range(5)]
        self.assertEqual(got, [(7, 11, 12), (15, 14, 3), (4, 8, 6), (6, 5, 1), (9, 12, 1)])
        self.assertEqual(self.rt.block_random_pos(self.server, 16, -64, 32)[1] in range(-64, -48), True)

    def test_ticking_chunks(self):
        near = SimpleNamespace(x=8.0, z=8.0, gamemode="survival", loaded_chunks={(0, 0), (7, 0), (8, 0), (5, 5)})
        spectator = SimpleNamespace(x=500.0, z=0.0, gamemode="spectator", loaded_chunks={(31, 0)})
        self.server.get_online_players = lambda: [near, spectator]
        # (7, 0) is 112 blocks away, (8, 0) 128 (not < 128), (5, 5) about 113
        self.assertEqual(self.rt.ticking_chunks(self.server), [(0, 0), (5, 5), (7, 0)])

    def test_section_cache(self):
        from world.block_index import scan_chunk
        from world.editing import set_world_block
        chunk = self.server.world_storage.load_generated_chunk(0, 0)
        cells = scan_chunk(self.server, 0, 0, chunk)["random_ticks"]
        self.assertEqual(cells.sections, ())
        set_world_block(self.server, 3, 100, 3, self.a.S("wheat"))
        self.assertEqual((dict(cells), cells.sections), ({164 << 8 | 3 << 4 | 3: self.a.S("wheat")}, (10,)))      # y 96..111
        self.rt.invalidate(self.server, 0, 0)
        self.assertIsNone(self.rt._TICKING.cells(self.server, 0, 0))
        self.assertEqual(scan_chunk(self.server, 0, 0, chunk)["random_ticks"], cells)

    def test_ticking_states(self):
        table = self.rt.ticking_states()
        self.assertIn(self.a.S("wheat", age="6"), table)
        self.assertNotIn(self.a.S("wheat", age="7"), table)
        self.assertNotIn(self.a.S("redstone_ore", lit="false"), table)
        self.assertIn(self.a.S("redstone_ore", lit="true"), table)

    def test_tick_grows_crops_in_a_ticking_chunk(self):
        for x in range(16):
            for z in range(16):
                self.crop((x, 64, z))
        player = SimpleNamespace(x=8.0, z=8.0, gamemode="survival", loaded_chunks={(0, 0)})
        self.server.get_online_players = lambda: [player]
        self.server.gamerules["randomTickSpeed"] = 300
        self.rt._rng.seed(1)
        asyncio.run(self.rt.tick(self.server, 0))
        ages = [int(self.props((x, 64, z))[1]["age"]) for x in range(16) for z in range(16)]
        self.assertGreater(sum(ages), 0)
        self.server.gamerules["randomTickSpeed"] = 0
        before = list(ages)
        asyncio.run(self.rt.tick(self.server, 0))
        self.assertEqual([int(self.props((x, 64, z))[1]["age"]) for x in range(16) for z in range(16)], before)


class CropTests(_Base):
    def test_growth_speed(self):
        self.crop()
        # the centre counts 3 (moist), the 8 around it only have stone below
        self.assertEqual(self.rt.growth_speed(self.level, "minecraft:wheat", 0, 64, 0), 4.0)
        for dx in (-1, 1):
            for dz in (-1, 0, 1):
                self.put((dx, 63, dz), "farmland", moisture="0")
        self.put((0, 63, -1), "farmland", moisture="7")
        self.put((0, 63, 1), "farmland", moisture="7")
        # 1 + 3 + 6 dry around (1/4 each) + 2 moist around (3/4 each)
        self.assertEqual(self.rt.growth_speed(self.level, "minecraft:wheat", 0, 64, 0), 7.0)
        self.put((1, 64, 0), "wheat")
        self.put((0, 64, 1), "wheat")      # same crop on both axes: halved
        self.assertEqual(self.rt.growth_speed(self.level, "minecraft:wheat", 0, 64, 0), 3.5)

    def test_wheat_grows_with_light(self):
        self.crop()
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "1")
        for x in range(16):                 # a roof over the whole chunk: dark below
            for z in range(16):
                self.put((x, 66, z), "stone")
        self.server._spawn_light_cache = {}
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "1")

    def test_growth_roll(self):
        self.crop()
        self.tick((0, 64, 0), _Rng(1))      # 25 / 4 = 6 -> nextInt(7) must be 0
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "0")

    def test_beetroot_skips_a_third(self):
        self.crop(name="beetroots")
        self.tick((0, 64, 0), _Rng(0))      # nextInt(3) == 0: no growth
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "0")
        self.tick((0, 64, 0), _Rng(1, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "1")

    def test_torchflower_becomes_a_flower(self):
        self.crop(name="torchflower_crop", age="1")
        self.tick((0, 64, 0), _Rng(1, 0))
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:torchflower")

    def test_stem_makes_fruit(self):
        self.crop(name="melon_stem", age="7")
        self.put((0, 63, -1), "dirt")
        self.tick((0, 64, 0), _Rng(0, 0))   # growth roll, then direction 0 = north
        self.assertEqual(self.props((0, 64, -1))[0], "minecraft:melon")
        self.assertEqual(self.props((0, 64, 0)), ("minecraft:attached_melon_stem", {"facing": "north"}))

    def test_stem_needs_dirt_or_farmland(self):
        self.crop(name="pumpkin_stem", age="7")
        self.tick((0, 64, 0), _Rng(0, 1))   # east: stone below
        self.assertEqual(self.props((1, 64, 0))[0], "minecraft:air")
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:pumpkin_stem")

    def test_cocoa_wart_berries(self):
        self.put((0, 64, 0), "cocoa", facing="north", age="0")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "1")
        self.put((2, 64, 0), "nether_wart", age="0")
        self.tick((2, 64, 0), _Rng(1))      # nextInt(10) != 0
        self.assertEqual(self.props((2, 64, 0))[1]["age"], "0")
        self.put((4, 64, 0), "sweet_berry_bush", age="1")
        self.tick((4, 64, 0))
        self.assertEqual(self.props((4, 64, 0))[1]["age"], "2")


class FarmlandTests(_Base):
    def test_dries_then_turns_to_dirt(self):
        self.put((0, 63, 0), "farmland", moisture="1")
        self.tick((0, 63, 0))
        self.assertEqual(self.props((0, 63, 0))[1]["moisture"], "0")
        self.tick((0, 63, 0))
        self.assertEqual(self.props((0, 63, 0))[0], "minecraft:dirt")

    def test_crop_keeps_dry_farmland(self):
        self.crop(moisture=0)
        self.tick((0, 63, 0))
        self.assertEqual(self.props((0, 63, 0))[0], "minecraft:farmland")

    def test_water_nearby_moistens(self):
        self.put((0, 63, 0), "farmland", moisture="0")
        self.put((4, 63, -4), "water", level="0")
        self.tick((0, 63, 0))
        self.assertEqual(self.props((0, 63, 0))[1]["moisture"], "7")

    def test_rain_moistens(self):
        self.put((0, 63, 0), "farmland", moisture="0")
        self.server.weather = "rain"
        self.tick((0, 63, 0))
        self.assertEqual(self.props((0, 63, 0))[1]["moisture"], "7")

    def test_turn_to_dirt_breaks_the_crop(self):
        self.crop(moisture=0, age="7")
        self.rt.turn_to_dirt(self.level, 0, 63, 0)
        asyncio.run(self.rt.flush(self.server, self.level))
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")
        self.assertIn("minecraft:wheat", [e.item_name for e in self.entities])


class RedstoneOreTests(_Base):
    def test_use_lights_and_random_tick_unlights(self):
        from world.block_behavior import BLOCK_BEHAVIORS
        self.put((0, 64, 0), "redstone_ore", lit="false")
        conn = self.a.conn(None)
        handled = asyncio.run(BLOCK_BEHAVIORS["minecraft:redstone_ore"].on_use(conn, self.server, 0, 64, 0, 1, 0))
        self.assertTrue(handled)
        self.assertEqual(self.props((0, 64, 0))[1]["lit"], "true")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["lit"], "false")

    def test_use_with_a_block_item_passes(self):
        from world.block_behavior import BLOCK_BEHAVIORS
        self.put((0, 64, 0), "deepslate_redstone_ore", lit="false")
        conn = self.a.conn("minecraft:stone")
        handled = asyncio.run(BLOCK_BEHAVIORS["minecraft:deepslate_redstone_ore"].on_use(
            conn, self.server, 0, 64, 0, 1, 0))
        self.assertFalse(handled)
        self.assertEqual(self.props((0, 64, 0))[1]["lit"], "true")

    def test_step_on_unless_sneaking(self):
        self.put((0, 63, 0), "redstone_ore", lit="false")
        conn = self.a.conn(None, pos=(0.5, 64.0, 0.5))
        conn.on_ground, conn.sneaking = True, True
        asyncio.run(self.rt.on_step(conn, self.server))
        self.assertEqual(self.props((0, 63, 0))[1]["lit"], "false")
        conn.sneaking = False
        asyncio.run(self.rt.on_step(conn, self.server))
        self.assertEqual(self.props((0, 63, 0))[1]["lit"], "true")


class _ObserverMixin:
    def test_growth_triggers_observer_but_no_block_update(self):
        """setBlock flag 2: the observer watching the crop fires (shape update)."""
        self.crop()
        self.put((0, 64, 1), "observer", facing="north", powered="false")   # faces the crop
        engine = self.server.redstone_engine
        for pos in ((0, 63, 0), (0, 64, 0), (0, 64, 1)):
            engine.on_block_change(*pos, 0, self.a.get(self.server, *pos))
        for _ in range(4):
            engine.tick()
        self.assertEqual(self.props((0, 64, 1))[1]["powered"], "false")
        self.tick((0, 64, 0))
        powered = []
        for _ in range(4):
            engine.tick()
            powered.append(self.props((0, 64, 1))[1]["powered"])
        self.assertIn("true", powered)


    def _bud_piston(self, flags):
        """A quasi-powered piston (redstone block two above) only extends on a block update."""
        engine = self.server.redstone_engine
        self.put((1, 64, 0), "piston", facing="up", extended="false")
        engine.on_block_change(1, 64, 0, 0, self.a.get(self.server, 1, 64, 0))
        self.put((1, 66, 0), "redstone_block")     # appears without updating the piston
        if hasattr(engine, "mirror_block"):
            engine.mirror_block(1, 66, 0, self.a.get(self.server, 1, 66, 0))
        if getattr(engine, "level", None) is not None:
            engine.level._chunks.clear()
        for _ in range(3):
            engine.tick()
        self.assertEqual(self.props((1, 64, 0))[1]["extended"], "false")
        self.put((0, 64, 0), "wheat", age="0")
        old = self.a.get(self.server, 0, 64, 0)
        self.put((0, 64, 0), "wheat", age="1")
        engine.on_block_change(0, 64, 0, old, self.a.get(self.server, 0, 64, 0), by_player=False, flags=flags)
        for _ in range(3):
            engine.tick()
        return self.props((1, 64, 0))[1]["extended"]

    def test_flag_two_sends_no_block_update(self):
        self.assertEqual(self._bud_piston(2), "false")

    def test_flag_three_sends_block_updates(self):
        self.assertEqual(self._bud_piston(3), "true")


class PythonObserverTests(_ObserverMixin, _Base):
    pass


class NativeObserverTests(_ObserverMixin, _Base):
    native = True


class PlantGrowthTests(_Base):
    def test_cactus_ages_then_grows_up_to_three(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "cactus", age="14")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "15")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 65, 0)), ("minecraft:cactus", {"age": "0"}))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "0")
        self.put((0, 65, 0), "cactus", age="15")
        self.tick((0, 65, 0))
        self.assertEqual(self.props((0, 66, 0))[0], "minecraft:cactus")
        self.put((0, 66, 0), "cactus", age="15")      # three tall: no more growth, no ageing
        self.tick((0, 66, 0))
        self.assertEqual(self.props((0, 67, 0))[0], "minecraft:air")
        self.assertEqual(self.props((0, 66, 0))[1]["age"], "15")

    def test_sugar_cane_needs_air_above(self):
        self.put((0, 63, 0), "sand")
        self.put((1, 63, 0), "water", level="0")
        self.put((0, 64, 0), "sugar_cane", age="15")
        self.put((0, 65, 0), "stone")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "15")
        self.put((0, 65, 0), "air")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 65, 0)), ("minecraft:sugar_cane", {"age": "0"}))

    def test_column_ageing_is_flag_four(self):
        calls = []
        engine = self.server.redstone_engine
        original = engine.on_block_change
        engine.on_block_change = lambda *a, **k: (calls.append(k), original(*a, **k))[1]
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "cactus", age="3")
        self.tick((0, 64, 0))
        self.assertEqual(calls, [{"by_player": False, "flags": 4}])
        self.assertEqual(self.level.changes, [])     # flag 4: the client is not told

    def test_bamboo_sapling_grows_a_stalk(self):
        self.put((0, 63, 0), "dirt")
        self.put((0, 64, 0), "bamboo_sapling")
        self.tick((0, 64, 0))
        self.assertEqual(self.props((0, 65, 0)), ("minecraft:bamboo", {"age": "0", "leaves": "small", "stage": "0"}))
        self.assertEqual(self.props((0, 64, 0)), ("minecraft:bamboo", {"age": "0", "leaves": "none", "stage": "0"}))

    def test_bamboo_needs_light_and_a_one_in_three(self):
        self.put((0, 63, 0), "dirt")
        self.put((0, 64, 0), "bamboo", age="0", leaves="none", stage="0")
        self.tick((0, 64, 0), _Rng(1))
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:air")
        self.assertNotIn(self.a.S("bamboo", age="0", leaves="none", stage="1"), self.rt.ticking_states())

    def test_bamboo_leaves_move_up(self):
        self.put((0, 63, 0), "dirt")
        for y, leaves in ((64, "none"), (65, "small"), (66, "large")):
            self.put((0, y, 0), "bamboo", age="0", leaves=leaves, stage="0")
        self.tick((0, 66, 0))
        got = [self.props((0, y, 0))[1] for y in (64, 65, 66, 67)]
        # growBamboo on the top stalk: one below -> small, two below -> none, itself stays large
        self.assertEqual([p["leaves"] for p in got], ["none", "small", "large", "large"])
        self.assertEqual(got[3]["age"], "1")         # bamboo two below: a thick stalk

    def test_bamboo_stage_one_at_fifteen(self):
        self.put((0, 48, 0), "dirt")
        for y in range(49, 64):
            self.put((0, y, 0), "bamboo", age="1", leaves="none", stage="0")
        self.tick((0, 63, 0))                         # height 15: always the last one
        self.assertEqual(self.props((0, 64, 0))[1]["stage"], "1")


class _SurvivalMixin:
    """updateShape schedules a tick; the tick breaks the plant with drops (both engines)."""

    def notify(self, pos, old=0):
        self.server.redstone_engine.on_block_change(*pos, old, self.a.get(self.server, *pos))

    def run_ticks(self, n=3):
        for _ in range(n):
            self.server.redstone_engine.tick()

    def drops(self):
        """Block names of the engine's drop effects (network/server.py turns them into items)."""
        return [self.a.blocks_of[p["state"]][0] for kind, p in self.server.redstone_engine.drain_pending_effects()
                if kind == "drop"]

    def test_cactus_breaks_next_to_a_solid_block(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "cactus", age="0")
        self.notify((0, 64, 0))
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:cactus")
        self.put((1, 64, 0), "oak_sign", rotation="0", waterlogged="false")   # isSolid, not a full block
        self.notify((1, 64, 0))
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:cactus")       # waits for the tick
        self.drops()
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")
        self.assertEqual(self.drops(), ["minecraft:cactus"])

    def test_cactus_keeps_a_ladder_neighbour(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "cactus", age="0")
        self.put((1, 64, 0), "ladder", facing="east", waterlogged="false")    # ladders are not solid
        self.notify((1, 64, 0))
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:cactus")

    def test_sugar_cane_breaks_when_the_water_goes(self):
        self.put((0, 63, 0), "dirt")
        self.put((1, 63, 0), "water", level="0")
        self.put((0, 64, 0), "sugar_cane", age="0")
        self.put((0, 65, 0), "sugar_cane", age="0")
        old = self.a.get(self.server, 1, 63, 0)
        self.put((1, 63, 0), "stone")
        self.notify((1, 63, 0), old)       # the dirt gets the shape update, not the cane: nothing yet
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:sugar_cane")
        old = self.a.get(self.server, 0, 63, 0)
        self.put((0, 63, 0), "sand")       # any change below re-checks: no water, it breaks
        self.notify((0, 63, 0), old)
        self.run_ticks(4)
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:air")   # the cane above follows
        self.assertEqual(self.drops(), ["minecraft:sugar_cane", "minecraft:sugar_cane"])

    def test_sugar_cane_on_waterlogged_neighbour_survives(self):
        self.put((0, 63, 0), "sand")
        self.put((1, 63, 0), "oak_slab", type="bottom", waterlogged="true")
        self.put((0, 64, 0), "sugar_cane", age="0")
        old = self.a.get(self.server, 0, 63, 0)
        self.put((0, 63, 0), "red_sand")
        self.notify((0, 63, 0), old)
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:sugar_cane")

    def test_bamboo_sapling_pops_without_soil(self):
        self.put((0, 63, 0), "dirt")
        self.put((0, 64, 0), "bamboo_sapling")
        old = self.a.get(self.server, 0, 63, 0)
        self.put((0, 63, 0), "air")
        self.notify((0, 63, 0), old)
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")
        self.assertEqual(self.drops(), ["minecraft:bamboo_sapling"])

    def test_bamboo_age_follows_a_thicker_stalk_above(self):
        self.put((0, 63, 0), "dirt")
        self.put((0, 64, 0), "bamboo", age="0", leaves="none", stage="0")
        self.put((0, 65, 0), "bamboo", age="1", leaves="small", stage="0")
        self.notify((0, 65, 0))
        self.assertEqual(self.props((0, 64, 0))[1]["age"], "1")


class PythonSurvivalTests(_SurvivalMixin, _Base):
    pass


class NativeSurvivalTests(_SurvivalMixin, _Base):
    native = True


class FlagTests(_Base):
    def test_growth_uses_flag_two(self):
        calls = []
        engine = self.server.redstone_engine
        original = engine.on_block_change

        def record(*args, **kwargs):
            calls.append(kwargs)
            return original(*args, **kwargs)

        engine.on_block_change = record
        self.crop()
        calls.clear()
        self.tick((0, 64, 0))
        self.assertEqual(calls, [{"by_player": False, "flags": 2}])


class GrowingPlantTickTests(_Base):
    """GrowingPlantHeadBlock.randomTick; the engine's updateShape turns the old head into the body."""

    def test_kelp_grows_into_water(self):
        self.put((0, 63, 0), "sand")
        for y in (64, 65, 66):
            self.put((0, y, 0), "water", level="0")
        self.put((0, 64, 0), "kelp", age="3")
        self.tick((0, 64, 0), _Rng(floats=[0.5]))          # 0.5 >= 0.14: no growth
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:water")
        self.tick((0, 64, 0), _Rng(floats=[0.1]))
        self.assertEqual(self.props((0, 65, 0)), ("minecraft:kelp", {"age": "4"}))
        self.assertEqual(self.props((0, 64, 0)), ("minecraft:kelp_plant", {}))

    def test_kelp_needs_water_and_stops_at_25(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "kelp", age="3")
        self.tick((0, 64, 0), _Rng(floats=[0.0]))          # air above: kelp only grows into water
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:air")
        self.assertNotIn(self.a.S("kelp", age="25"), self.rt.ticking_states())
        self.assertIn(self.a.S("kelp", age="24"), self.rt.ticking_states())

    def test_nether_vines_grow_into_air(self):
        self.put((0, 70, 0), "netherrack")
        self.put((0, 69, 0), "weeping_vines", age="0")
        self.tick((0, 69, 0), _Rng(floats=[0.05]))
        self.assertEqual(self.props((0, 68, 0)), ("minecraft:weeping_vines", {"age": "1"}))
        self.assertEqual(self.props((0, 69, 0))[0], "minecraft:weeping_vines_plant")
        self.put((0, 63, 0), "netherrack")
        self.put((0, 64, 0), "twisting_vines", age="10")
        self.tick((0, 64, 0), _Rng(floats=[0.1]))          # 0.1 is not < 0.1
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:air")
        self.tick((0, 64, 0), _Rng(floats=[0.09]))
        self.assertEqual(self.props((0, 65, 0)), ("minecraft:twisting_vines", {"age": "11"}))

    def test_cave_vines_berries(self):
        self.put((0, 70, 0), "stone")
        self.put((0, 69, 0), "cave_vines", age="0", berries="true")
        self.tick((0, 69, 0), _Rng(floats=[0.0, 0.5]))
        self.assertEqual(self.props((0, 68, 0)), ("minecraft:cave_vines", {"age": "1", "berries": "false"}))
        # the old head became the body and kept its berries
        self.assertEqual(self.props((0, 69, 0)), ("minecraft:cave_vines_plant", {"berries": "true"}))
        self.tick((0, 68, 0), _Rng(floats=[0.0, 0.1]))     # 0.1 < 0.11: berries
        self.assertEqual(self.props((0, 67, 0)), ("minecraft:cave_vines", {"age": "2", "berries": "true"}))


class VineTickTests(_Base):
    """VineBlock.randomTick: randrange(4) == 0, then Direction.values()[randrange(6)]
    (0 down, 1 up, 2 north, 3 south, 4 west, 5 east)."""

    def vine(self, pos, **faces):
        props = {d: "false" for d in ("up", "north", "east", "south", "west")}
        props.update({k: "true" for k in faces})
        self.put(pos, "vine", **props)

    def faces(self, pos):
        name, props = self.props(pos)
        return name, sorted(k for k, v in props.items() if v == "true")

    def test_grows_up_with_the_faces_that_hold(self):
        self.put((0, 64, -1), "stone")
        self.put((0, 65, -1), "stone")
        self.vine((0, 64, 0), north=True)
        self.tick((0, 64, 0), _Rng(0, 1, 1, 1, 1, 1))      # up; nextBoolean false for each side
        self.assertEqual(self.faces((0, 65, 0)), ("minecraft:vine", ["north"]))

    def test_takes_the_top_face(self):
        self.put((0, 64, -1), "stone")
        self.put((0, 65, 0), "stone")
        self.vine((0, 64, 0), north=True)
        self.tick((0, 64, 0), _Rng(0, 1))
        self.assertEqual(self.faces((0, 64, 0)), ("minecraft:vine", ["north", "up"]))

    def test_takes_a_side_face(self):
        self.put((0, 64, -1), "stone")
        self.put((1, 64, 0), "stone")
        self.vine((0, 64, 0), north=True)
        self.tick((0, 64, 0), _Rng(0, 5))                  # east: a full face there
        self.assertEqual(self.faces((0, 64, 0)), ("minecraft:vine", ["east", "north"]))

    def test_rounds_a_corner(self):
        self.put((0, 64, -1), "stone")
        self.put((1, 64, -1), "stone")
        self.vine((0, 64, 0), north=True)
        self.tick((0, 64, 0), _Rng(0, 5))                  # east into air; north (counter-clockwise of east) holds there
        self.assertEqual(self.faces((1, 64, 0)), ("minecraft:vine", ["north"]))

    def test_hangs_down_with_random_faces(self):
        self.put((0, 70, -1), "stone")
        self.put((0, 70, 1), "stone")
        self.vine((0, 70, 0), north=True, south=True)
        self.tick((0, 70, 0), _Rng(0, 0, 0, 1, 1, 1))      # down; copyRandomFaces: north yes, the rest no
        self.assertEqual(self.faces((0, 69, 0)), ("minecraft:vine", ["north"]))

    def test_no_sideways_spread_with_five_vines_near(self):
        for x in range(5):
            self.put((x, 64, -1), "stone")
            self.vine((x, 64, 0), north=True)
        self.put((0, 64, 1), "stone")
        self.tick((0, 64, 0), _Rng(0, 3))                  # south: canSpread fails
        self.assertEqual(self.faces((0, 64, 0)), ("minecraft:vine", ["north"]))

    def test_gamerule_and_one_in_four(self):
        self.put((0, 64, -1), "stone")
        self.put((0, 65, 0), "stone")
        self.vine((0, 64, 0), north=True)
        self.tick((0, 64, 0), _Rng(1, 1))
        self.server.gamerules["doVinesSpread"] = False
        self.tick((0, 64, 0), _Rng(0, 1))
        self.assertEqual(self.faces((0, 64, 0)), ("minecraft:vine", ["north"]))


class _GrowingPlantShapeMixin(_SurvivalMixin):
    """GrowingPlantBlock / VineBlock updateShape in both engines."""

    def replace(self, pos, name, **props):
        old = self.a.get(self.server, *pos)
        self.put(pos, name, **props)
        self.notify(pos, old)

    def test_kelp_body_becomes_a_head_when_the_top_goes(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "kelp_plant")
        self.put((0, 65, 0), "kelp", age="7")
        self.replace((0, 65, 0), "water", level="0")
        name, props = self.props((0, 64, 0))
        self.assertEqual(name, "minecraft:kelp")
        self.assertIn(int(props["age"]), range(25))

    def test_kelp_above_a_gap_breaks_on_the_tick(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "kelp_plant")
        self.put((0, 65, 0), "kelp_plant")
        self.put((0, 66, 0), "kelp", age="7")
        self.drops()
        self.replace((0, 64, 0), "water", level="0")
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:kelp_plant")    # waits for the tick
        self.run_ticks(4)
        self.assertEqual(self.props((0, 65, 0))[0], "minecraft:air")
        self.assertEqual(self.props((0, 66, 0))[0], "minecraft:air")
        self.assertEqual(self.drops(), ["minecraft:kelp_plant", "minecraft:kelp"])

    def test_kelp_does_not_stay_on_magma(self):
        self.put((0, 63, 0), "sand")
        self.put((0, 64, 0), "kelp", age="0")
        self.replace((0, 63, 0), "magma_block")
        self.run_ticks()
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")

    def test_weeping_vines_hang_from_a_sturdy_face(self):
        self.put((0, 70, 0), "netherrack")
        self.put((0, 69, 0), "weeping_vines_plant")
        self.put((0, 68, 0), "weeping_vines", age="3")
        self.replace((0, 70, 0), "oak_slab", type="top", waterlogged="false")      # no full bottom face
        self.run_ticks(4)
        self.assertEqual(self.props((0, 69, 0))[0], "minecraft:air")
        self.assertEqual(self.props((0, 68, 0))[0], "minecraft:air")

    def test_cave_vines_head_keeps_the_berries(self):
        self.put((0, 70, 0), "stone")
        self.put((0, 69, 0), "cave_vines_plant", berries="true")
        self.put((0, 68, 0), "cave_vines", age="5", berries="false")
        self.replace((0, 68, 0), "air")
        name, props = self.props((0, 69, 0))
        self.assertEqual((name, props["berries"]), ("minecraft:cave_vines", "true"))

    def test_vine_drops_a_face_and_goes_without_any(self):
        for d in ((0, 64, -1), (1, 64, 0)):
            self.put(d, "stone")
        self.put((0, 64, 0), "vine", up="false", north="true", east="true", south="false", west="false")
        self.replace((1, 64, 0), "air")
        self.assertEqual(self.props((0, 64, 0))[1]["east"], "false")
        self.assertEqual(self.props((0, 64, 0))[1]["north"], "true")
        self.replace((0, 64, -1), "air")
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:air")

    def test_vine_holds_on_to_the_vine_above(self):
        self.put((0, 65, -1), "stone")
        self.put((0, 64, -1), "stone")
        self.put((0, 65, 0), "vine", up="false", north="true", east="false", south="false", west="false")
        self.put((0, 64, 0), "vine", up="false", north="true", east="false", south="false", west="false")
        self.replace((0, 64, -1), "air")
        self.assertEqual(self.props((0, 64, 0))[1]["north"], "true")


class PythonGrowingPlantShapeTests(_GrowingPlantShapeMixin, _Base):
    pass


class NativeGrowingPlantShapeTests(_GrowingPlantShapeMixin, _Base):
    native = True


if __name__ == "__main__":
    unittest.main()
