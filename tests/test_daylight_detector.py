"""Daylight detectors (batch 2b): DaylightDetectorBlock.updateSignalStrength, the ticker, use."""

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

# (day time, weather 0 clear / 1 rain / 2 thunder, inverted, power) at sky light 15, from the
# 1.21.1 code run in Java (Mth.cos from the server jar)
VANILLA = [
    (0, 0, 0, 7), (0, 0, 1, 0), (0, 1, 0, 6), (0, 1, 1, 3), (0, 2, 0, 4), (0, 2, 1, 6),
    (6031, 0, 0, 15), (6031, 0, 1, 0), (6031, 1, 0, 12), (6031, 1, 1, 3), (6031, 2, 0, 10), (6031, 2, 1, 5),
    (12025, 0, 0, 7), (12025, 1, 0, 5), (12025, 2, 1, 6),
    (13024, 0, 0, 2), (13024, 0, 1, 6), (13024, 2, 1, 9),
    (18019, 0, 0, 0), (18019, 0, 1, 11), (18019, 2, 1, 11),
    (22977, 0, 0, 2), (22977, 1, 1, 8), (23014, 2, 0, 2),
]


class SignalTests(unittest.TestCase):
    def test_matches_vanilla(self):
        from world.daylight_detector import signal_for
        for day_time, weather, inverted, power in VANILLA:
            got = signal_for(15, day_time, 1.0 if weather else 0.0, 1.0 if weather == 2 else 0.0, bool(inverted))
            self.assertEqual(got, power, (day_time, weather, inverted))

    def test_mth_cos_table(self):
        from world.daylight_detector import mth_cos
        self.assertEqual(mth_cos(0.0), 1.0)
        self.assertAlmostEqual(mth_cos(3.1415927), -1.0, places=6)
        self.assertEqual(mth_cos(1.5707964), mth_cos(-4.712389))


class _Base(unittest.TestCase):
    native = False

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, _ = self.a.world()
        self.server.weather = "clear"
        self.server._time_manager = SimpleNamespace(day_time_total=6000)
        self.player = SimpleNamespace(x=8.0, z=8.0, gamemode="survival", loaded_chunks={(0, 0)})
        self.server.get_online_players = lambda: [self.player]
        self.server.__dict__.pop("_spawn_light_cache", None)
        from world import daylight_detector
        self.dd = daylight_detector

    def tearDown(self):
        from world.block_behavior import container_manager
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    def put(self, pos, name, **props):
        self.a.put(self.server, *pos, self.a.S(name, **props))

    def props(self, pos):
        return self.a.blocks_of[self.a.get(self.server, *pos)]

    def tick(self, game_time):
        asyncio.run(self.dd.tick(self.server, game_time))

    def detector(self, pos=(0, 64, 0), power=0, inverted=False):
        self.put(pos, "daylight_detector", power=str(power), inverted="true" if inverted else "false")
        self.dd.invalidate(self.server, pos[0] >> 4, pos[2] >> 4)


class _DetectorMixin:
    def test_noon_full_power_every_20_ticks(self):
        self.detector()
        self.tick(19)
        self.assertEqual(self.props((0, 64, 0))[1]["power"], "0")
        self.tick(20)
        self.assertEqual(self.props((0, 64, 0))[1]["power"], "15")

    def test_covered_detector_and_rain(self):
        self.detector()
        self.server.weather = "thunder"
        self.tick(40)
        self.assertEqual(self.props((0, 64, 0))[1]["power"], "10")
        for dx in (-1, 0, 1):                  # a closed box: no sky light gets in from the sides
            for dz in (-1, 0, 1):
                self.put((dx, 65, dz), "stone")
                if dx or dz:
                    self.put((dx, 64, dz), "stone")
        self.server.__dict__.pop("_spawn_light_cache", None)
        self.tick(60)
        self.assertEqual(self.props((0, 64, 0))[1]["power"], "0")

    def test_inverted_at_night(self):
        self.server._time_manager.day_time_total = 18019 + 24000 * 3     # day count does not matter
        self.detector(inverted=True)
        self.tick(20)
        self.assertEqual(self.props((0, 64, 0))[1]["power"], "11")

    def test_powers_a_lamp(self):
        self.detector()
        self.put((1, 64, 0), "redstone_lamp", lit="false")
        self.tick(20)
        self.assertEqual(self.props((1, 64, 0))[1]["lit"], "true")

    def test_use_flips_inverted_and_updates(self):
        self.detector(power=15)
        behavior = self.dd.DaylightDetectorBehavior()
        conn = SimpleNamespace(gamemode="survival")
        self.assertTrue(asyncio.run(behavior.on_use(conn, self.server, 0, 64, 0, 1, 0)))
        self.assertEqual(self.props((0, 64, 0))[1], {"inverted": "true", "power": "0"})
        conn.gamemode = "adventure"                                      # Player.mayBuild: PASS
        self.assertFalse(asyncio.run(behavior.on_use(conn, self.server, 0, 64, 0, 1, 0)))
        self.assertEqual(self.props((0, 64, 0))[1]["inverted"], "true")

    def test_found_after_a_world_edit(self):
        self.tick(20)                                                    # scans the empty chunk
        from world.editing import set_world_block
        set_world_block(self.server, 3, 64, 3, self.a.S("daylight_detector", power="0", inverted="false"))
        self.tick(40)
        self.assertEqual(self.props((3, 64, 3))[1]["power"], "15")


class PythonDetectorTests(_DetectorMixin, _Base):
    pass


class NativeDetectorTests(_DetectorMixin, _Base):
    native = True


if __name__ == "__main__":
    unittest.main()
