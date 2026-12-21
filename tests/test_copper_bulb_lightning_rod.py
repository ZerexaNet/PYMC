"""Copper bulbs and lightning rods (batch 2c), on both redstone engines."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402


class _Base(unittest.TestCase):
    native = False

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, _ = self.a.world()
        self.engine = self.server.redstone_engine
        self.player = SimpleNamespace(x=8.0, z=8.0, gamemode="survival", loaded_chunks={(0, 0), (1, 0)})
        self.server.get_online_players = lambda: [self.player]

    def tearDown(self):
        from world.block_behavior import container_manager
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    def put(self, pos, name, notify=True, **props):
        old = self.a.get(self.server, *pos)
        self.a.put(self.server, *pos, self.a.S(name, **props))
        if notify:
            self.engine.on_block_change(*pos, old, self.a.get(self.server, *pos))

    def props(self, pos):
        return self.a.blocks_of[self.a.get(self.server, *pos)]

    def run_ticks(self, n):
        for _ in range(n):
            self.engine.tick()

    def use(self, pos):
        self.engine.on_player_interact(*pos, SimpleNamespace(gamemode="survival"))

    def sounds(self):
        return [p["sound"] for kind, p in self.engine.drain_pending_effects() if kind == "sound"]


class _BulbMixin:
    def bulb(self, pos=(0, 64, 0), name="copper_bulb", lit=False, powered=False):
        self.put(pos, name, lit="true" if lit else "false", powered="true" if powered else "false")

    def test_each_rising_edge_flips(self):
        self.bulb()
        self.put((0, 64, 1), "lever", face="floor", facing="north", powered="false")
        self.sounds()
        self.use((0, 64, 1))
        self.assertEqual(self.props((0, 64, 0))[1], {"lit": "true", "powered": "true"})
        self.assertIn("minecraft:block.copper_bulb.turn_on", self.sounds())
        self.use((0, 64, 1))                                  # falling edge: stays lit
        self.assertEqual(self.props((0, 64, 0))[1], {"lit": "true", "powered": "false"})
        self.use((0, 64, 1))
        self.assertEqual(self.props((0, 64, 0))[1], {"lit": "false", "powered": "true"})
        self.assertIn("minecraft:block.copper_bulb.turn_off", self.sounds())

    def test_placed_next_to_power_lights(self):
        self.put((1, 64, 0), "redstone_block")
        self.bulb(name="waxed_oxidized_copper_bulb")
        self.assertEqual(self.props((0, 64, 0))[1], {"lit": "true", "powered": "true"})

    def test_comparator_reads_fifteen_when_lit(self):
        self.bulb(lit=True)
        self.put((1, 64, 0), "comparator", facing="west", mode="compare", powered="false")
        self.put((2, 64, 0), "redstone_lamp", lit="false")
        self.run_ticks(4)
        self.assertEqual(self.props((1, 64, 0))[1]["powered"], "true")
        self.assertEqual(self.props((2, 64, 0))[1]["lit"], "true")


class _RodMixin:
    def rod(self, pos=(0, 65, 0), facing="up", powered=False):
        self.put(pos, "lightning_rod", facing=facing, powered="true" if powered else "false", waterlogged="false")

    def test_strike_powers_for_eight_ticks(self):
        self.put((0, 64, 0), "redstone_lamp", lit="false")
        self.rod()
        self.put((1, 65, 0), "redstone_lamp", lit="false")
        self.engine.on_lightning_strike(0, 65, 0)
        self.assertEqual(self.props((0, 65, 0))[1]["powered"], "true")
        self.assertEqual(self.props((0, 64, 0))[1]["lit"], "true")    # strong power into the block it stands on
        self.assertEqual(self.props((1, 65, 0))[1]["lit"], "true")    # weak power around
        self.run_ticks(7)
        self.assertEqual(self.props((0, 65, 0))[1]["powered"], "true")
        self.run_ticks(1)
        self.assertEqual(self.props((0, 65, 0))[1]["powered"], "false")
        self.run_ticks(5)                                             # lamps go out 4 ticks later
        self.assertEqual(self.props((0, 64, 0))[1]["lit"], "false")

    def test_strong_power_only_towards_facing(self):
        self.put((0, 64, 0), "stone")
        self.rod()
        self.put((0, 63, 0), "redstone_lamp", lit="false")            # under the stone: powered through it
        self.put((2, 65, 0), "stone")
        self.rod(pos=(1, 65, 0), facing="up")
        self.put((3, 65, 0), "redstone_lamp", lit="false")            # beside stone the rod only weakly powers
        self.engine.on_lightning_strike(0, 65, 0)
        self.engine.on_lightning_strike(1, 65, 0)
        self.assertEqual(self.props((0, 63, 0))[1]["lit"], "true")
        self.assertEqual(self.props((3, 65, 0))[1]["lit"], "false")

    def test_powered_rod_without_its_tick_turns_off(self):
        self.rod(powered=True)
        self.assertEqual(self.props((0, 65, 0))[1]["powered"], "false")

    def test_strike_on_other_blocks_does_nothing(self):
        self.put((0, 64, 0), "stone")
        self.engine.on_lightning_strike(0, 64, 0)
        self.assertEqual(self.props((0, 64, 0))[0], "minecraft:stone")


class _TargetMixin:
    def test_bolt_goes_to_an_open_rod(self):
        from world.lightning import find_lightning_rod, power_lightning_rod, strike_target
        self.put((20, 64, 3), "lightning_rod", facing="up", powered="false", waterlogged="false")
        self.assertEqual(strike_target(self.server, 4.3, 70.0, 9.1), (20.5, 65.0, 3.5))
        self.assertTrue(power_lightning_rod(self.server, 20.5, 65.0, 3.5))
        self.assertEqual(self.props((20, 64, 3))[1]["powered"], "true")
        self.put((20, 80, 3), "stone")                                # no longer the top block
        self.assertIsNone(find_lightning_rod(self.server, 4, 64, 9))
        self.assertEqual(strike_target(self.server, 4.3, 70.0, 9.1), (4.3, 70.0, 9.1))

    def test_range_and_loaded_chunks(self):
        from world.lightning import find_lightning_rod
        self.put((20, 64, 3), "lightning_rod", facing="up", powered="false", waterlogged="false")
        self.assertEqual(find_lightning_rod(self.server, 20, 64, 3 + 128), (20, 64, 3))
        self.assertIsNone(find_lightning_rod(self.server, 20, 64, 3 + 129))
        self.player.loaded_chunks = {(0, 0)}
        self.assertIsNone(find_lightning_rod(self.server, 20, 64, 3))

    def test_nearest_rod_wins(self):
        from world.lightning import find_lightning_rod
        for x in (2, 12):
            self.put((x, 64, 0), "lightning_rod", facing="up", powered="false", waterlogged="false")
        self.assertEqual(find_lightning_rod(self.server, 9, 64, 0), (12, 64, 0))


class PythonTests(_BulbMixin, _RodMixin, _TargetMixin, _Base):
    pass


class NativeTests(_BulbMixin, _RodMixin, _TargetMixin, _Base):
    native = True


if __name__ == "__main__":
    unittest.main()
