"""The update-suppression switch on both engines (user's choice A1).

true (vanilla): max-chained-neighbor-updates applies, and an exception ends its whole update chain.
false: no limit, and a failing update skips only itself. Blocks already set stay either way, the
error is logged and the engine goes on. No natural way to raise an exception in a 1.21.1 block update
is known, so these tests make updates at chosen positions fail."""

import logging
import random
import unittest

from rs_harness import S, World
from test_native_engine import HAVE_NATIVE, _snapshot
from test_switch_differential import SIZE, _apply, _piston_state, _script
from world import tech_features


def fault(w, pos, on=True):
    lib = getattr(w.engine, "lib", None)
    if lib is not None:
        lib.vrs_test_fault(*pos, int(on))
    elif on:
        w.engine.level.test_faults.add(pos)
    else:
        w.engine.level.test_faults.discard(pos)


class UpdateSuppressionTest(unittest.TestCase):
    native = False

    def setUp(self):
        self.addCleanup(tech_features.reset)
        logger = logging.getLogger("PyMC.红石")
        logger.disabled = True
        self.addCleanup(setattr, logger, "disabled", False)
        self.w = World(native=self.native)
        self.w.allow_errors = True

    def lamps(self):
        """A lamp west and one east of (0, 64, 0): updates run west, east, down, up, north, south."""
        for x in (-1, 1):
            self.w.set(x, 64, 0, S("redstone_lamp"))
        return lambda: [self.w.props(x, 64, 0)["lit"] for x in (-1, 1)]

    def test_error_ends_the_chain(self):
        lit = self.lamps()
        fault(self.w, (1, 64, 0))
        self.w.set(0, 64, 0, S("redstone_block"))
        self.assertEqual(lit(), ["true", "false"])          # what ran before the error stays
        self.assertEqual(self.w.name(0, 64, 0), "redstone_block")
        self.assertEqual(self.w.engine.update_errors, 1)

        self.setUp()
        lit = self.lamps()
        fault(self.w, (-1, 64, 0))
        self.w.set(0, 64, 0, S("redstone_block"))
        self.assertEqual(lit(), ["false", "false"])         # the rest of the chain is gone

    def test_switch_off_skips_only_the_failing_update(self):
        self.w.rule("update-suppression", False)
        lit = self.lamps()
        fault(self.w, (-1, 64, 0))
        self.w.set(0, 64, 0, S("redstone_block"))
        self.assertEqual(lit(), ["false", "true"])
        self.assertGreater(self.w.engine.update_errors, 0)

    def test_the_engine_goes_on(self):
        lit = self.lamps()
        fault(self.w, (-1, 64, 0))
        self.w.set(0, 64, 0, S("redstone_block"))
        fault(self.w, (-1, 64, 0), on=False)
        self.w.set(0, 64, 0, 0)
        self.w.set(0, 64, 0, S("redstone_block"))
        self.w.tick(5)
        self.assertEqual(lit(), ["true", "true"])

    def test_error_in_one_scheduled_tick_keeps_the_others(self):
        for z in (0, 4):        # two repeaters that switch on in the same tick
            self.w.set(1, 64, z, S("repeater", facing="west"))
            self.w.set(2, 64, z, S("redstone_lamp"))
        fault(self.w, (2, 64, 0))
        for z in (0, 4):
            self.w.set(0, 64, z, S("redstone_block"))
        self.w.tick(3)
        self.assertEqual([self.w.props(1, 64, z)["powered"] for z in (0, 4)], ["true", "true"])
        self.assertEqual([self.w.props(2, 64, z)["lit"] for z in (0, 4)], ["false", "true"])

    def test_a_failed_click_counts_as_handled(self):
        self.w.set(0, 64, 0, S("lever", face="floor"))
        fault(self.w, (1, 64, 0))
        self.assertTrue(self.w.use(0, 64, 0))
        self.assertEqual(self.w.props(0, 64, 0)["powered"], "true")

    def test_changed_blocks_reach_the_clients(self):
        self.lamps()
        self.w.engine.get_visual_updates()
        fault(self.w, (1, 64, 0))
        self.w.set(0, 64, 0, S("redstone_block"))
        self.assertIn((-1, 64, 0, S("redstone_lamp", lit="true")), self.w.engine.get_visual_updates())

    def test_limit_only_applies_while_on(self):
        self.w.rule("max-chained-neighbor-updates", 0)
        for on, lit_after in ((True, ["false", "false"]), (False, ["true", "true"])):
            self.w.rule("update-suppression", on)
            lit = self.lamps()
            self.w.set(0, 64, 0, S("redstone_block"))
            self.assertEqual(lit(), lit_after)
            self.w.set(0, 64, 0, 0)

    def test_errors_are_logged_without_flooding(self):
        logger = logging.getLogger("PyMC.红石")
        logger.disabled = False
        fault(self.w, (1, 64, 0))
        with self.assertLogs(logger, "ERROR") as logs:
            for _ in range(5):
                self.w.set(0, 64, 0, S("redstone_block"))
                self.w.set(0, 64, 0, 0)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("injected fault", logs.output[0])


@unittest.skipUnless(HAVE_NATIVE, "native engine not built")
class NativeUpdateSuppressionTest(UpdateSuppressionTest):
    native = True


@unittest.skipUnless(HAVE_NATIVE, "native engine not built")
class DifferentialTest(unittest.TestCase):
    """Random circuits with failing blocks: both engines stop, skip and go on at the same updates."""

    def setUp(self):
        self.addCleanup(tech_features.reset)
        logger = logging.getLogger("PyMC.红石")
        logger.disabled = True
        self.addCleanup(setattr, logger, "disabled", False)

    def run_both(self, seed, faults):
        worlds = (World(native=False), World(native=True))
        for w in worlds:
            w.allow_errors = True
            for pos in faults:
                fault(w, pos)
        for step, (op, a, b) in enumerate(_script(seed, _piston_state)):
            for _ in range(a if op == "tick" else 1):
                for w in worlds:
                    w.tick() if op == "tick" else _apply(w, op, a, b)
                label = f"seed {seed}, step {step}"
                self.assertEqual(*(_snapshot(w, SIZE) for w in worlds), label)
                self.assertEqual(*(w.engine.update_errors for w in worlds), label)
        return _snapshot(worlds[0], SIZE), worlds[0].engine.update_errors

    def test_failing_blocks(self):
        for on in (True, False):
            tech_features.set_value("update-suppression", on)
            errors = 0
            for seed in range(20):
                rng = random.Random(seed)
                faults = {(rng.randrange(SIZE), 64 + rng.randrange(SIZE - 2), rng.randrange(SIZE)) for _ in range(3)}
                errors += self.run_both(seed, faults)[1]
            self.assertGreater(errors, 100)

    def test_off_ignores_the_limit(self):
        for seed in range(10):
            tech_features.reset()
            vanilla = self.run_both(seed, ())
            tech_features.set_value("update-suppression", False)
            tech_features.set_value("max-chained-neighbor-updates", 1)
            self.assertEqual(self.run_both(seed, ()), vanilla)


if __name__ == "__main__":
    unittest.main()
