"""Every 生电 switch (world/tech_features.py) against both redstone engines.

For each switch setting, random circuits run step by step on the Python
reference engine and on the native C++ engine and must stay block-for-block
identical (spawn the same primed TNT, send the same game events).  Each switch must also really act:
with it off, some circuits end differently from the same circuits with every
switch at its vanilla default.
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from rs_harness import World, S  # noqa: E402
from test_native_engine import HAVE_NATIVE, _random_state, _snapshot, HORIZ, ALL6  # noqa: E402
from world import tech_features, vibrations  # noqa: E402

SIZE = 5


def _piston_state(rng):
    """Blocks the switches are about: pistons, slime, TNT, rails, carpet, falling blocks, QC and BUD setups."""
    kind = rng.choice((
        "piston", "piston", "sticky_piston", "sticky_piston", "slime_block", "honey_block", "redstone_block",
        "redstone_block", "redstone_wire", "redstone_torch", "lever", "observer", "repeater", "tnt", "tnt",
        "rail", "powered_rail", "detector_rail", "red_carpet", "white_carpet", "sand", "gravel", "anvil",
        "red_concrete_powder", "dead_tube_coral_wall_fan", "dispenser", "dropper", "stone", "glass", "air", "air"))
    if kind in ("piston", "sticky_piston", "observer", "dispenser", "dropper"):
        return S(kind, facing=rng.choice(ALL6))
    if kind in ("anvil", "dead_tube_coral_wall_fan"):
        return S(kind, facing=rng.choice(HORIZ))
    if kind == "repeater":
        return S(kind, facing=rng.choice(HORIZ), delay=str(rng.randint(1, 4)))
    if kind == "lever":
        return S(kind, face=rng.choice(("floor", "wall", "ceiling")), facing=rng.choice(HORIZ))
    if kind in ("rail", "powered_rail", "detector_rail"):
        return S(kind, shape=rng.choice(("north_south", "east_west")))
    return S(kind)


def _sculk_state(rng):
    """Sculk sensors among the parts they drive."""
    kind = rng.choice(("sculk_sensor", "sculk_sensor", "calibrated_sculk_sensor", "comparator", "comparator",
                       "sculk_shrieker"))
    if rng.random() < 0.5:
        return _piston_state(rng)
    if kind == "sculk_sensor":
        return S(kind)
    if kind == "sculk_shrieker":
        return S(kind, can_summon=rng.choice(("true", "false")))
    return S(kind, facing=rng.choice(HORIZ))


def _sculk_script(seed):
    """Random circuits where some steps are a vibration arriving at every sensor."""
    rng = random.Random(seed)
    script = []
    for op in _script(seed, _sculk_state):
        script.append(op)
        if rng.random() < 0.3:
            script.append(("sculk", (rng.randint(1, 15), rng.randint(1, 15)), None))
    return script


def _script(seed, palette):
    rng = random.Random(seed)
    script = []
    for _ in range(rng.randint(40, 120)):
        op = rng.random()
        pos = (rng.randrange(SIZE), 64 + rng.randrange(SIZE - 2), rng.randrange(SIZE))
        if op < 0.65:
            script.append(("set", pos, palette(rng)))
        elif op < 0.80:
            script.append(("poke", pos, palette(rng)))       # budded: no update
        elif op < 0.90:
            script.append(("use", pos, None))
        else:
            # 1-tick gaps make extend-then-retract in one tick (0t) likely
            script.append(("tick", rng.choice((1, 1, 2, 3, 6)), None))
    script.append(("tick", 40, None))
    return script


def _zero_tick_base(rng):
    """A sticky piston pushing a block, powered by on/off pulses with 0-2 tick gaps (0t when the gap is 0)."""
    ops = [("set", (0, 64, 0), S("sticky_piston", facing="east")),
           ("set", (1, 64, 0), S(rng.choice(("gold_block", "slime_block", "sand", "red_carpet", "rail"))))]
    for _ in range(rng.randint(2, 5)):
        ops.append(("set", (0, 64, 1), S("redstone_block")))
        if rng.random() < 0.7:
            ops.append(("tick", rng.choice((1, 1, 2)), None))
        ops.append(("set", (0, 64, 1), S("air")))
        ops.append(("tick", rng.choice((1, 3, 6)), None))
    return ops, {(0, 64, 0), (1, 64, 0), (0, 64, 1), (2, 64, 0)}


def _tnt_duper_base(rng):
    """The budded-TNT slime duper of test_redstone_vanilla.TntDuplication, fired a few times."""
    ops = [("set", (0, 65, 0), S("sticky_piston", facing="east")),
           ("set", (1, 65, 0), S("slime_block")),
           ("set", (3, 65, 1), S("stone")),
           ("set", (2, 65, 1), S("dead_tube_coral_wall_fan", facing="west")),
           ("set", (1, 65, 1), S("tnt")),
           ("poke", (0, 65, 1), S("redstone_block"))]
    for _ in range(rng.randint(1, 3)):
        ops.append(("set", (0, 66, 0), S("redstone_block")))
        ops.append(("tick", rng.choice((2, 4, 6)), None))
        ops.append(("set", (0, 66, 0), S("air")))
        ops.append(("tick", rng.choice((2, 4, 6)), None))
    return ops, {(0, 65, 0), (1, 65, 0), (2, 65, 0), (3, 65, 0), (1, 65, 1), (2, 65, 1), (3, 65, 1),
                 (0, 65, 1), (0, 66, 0)}


def _contraption_script(seed, base):
    """A known contraption with random ops interleaved on the cells it does not use."""
    rng = random.Random(seed)
    ops, used = base(rng)
    script = []
    for op in ops:
        script.append(op)
        while rng.random() < 0.35:
            pos = (rng.randrange(SIZE), 64 + rng.randrange(SIZE - 2), rng.randrange(SIZE))
            if pos not in used:
                script.append((rng.choice(("set", "set", "poke")), pos, _piston_state(rng)))
    script.append(("tick", 40, None))
    return script


def _apply(w, op, a, b):
    if op == "set":
        w.set(*a, b)
    elif op == "poke":
        w.poke(*a, b)
    elif op == "use":
        w.use(*a)
    elif op == "sculk":
        for x in range(SIZE):
            for y in range(64, 64 + SIZE):
                for z in range(SIZE):
                    w.engine.on_sculk_activate(x, y, z, *a)
                    w.engine.on_shriek(x, y, z)


def _final(script):
    """End state on the Python engine alone."""
    w = World(native=False)
    for op, a, b in script:
        if op == "tick":
            w.tick(a)
        else:
            _apply(w, op, a, b)
    return _snapshot(w, SIZE), len(w.entities)


# (switch, value away from the vanilla default)
# update-suppression only shows with a low chain limit or a failing update: tests/test_update_suppression.py
SETTINGS = [(key, False) for key in tech_features.FEATURES if key != "update-suppression"] + [
    ("max-chained-neighbor-updates", 0),
    ("max-chained-neighbor-updates", 1),
    ("max-chained-neighbor-updates", 8),
]


@unittest.skipUnless(HAVE_NATIVE, "native engine not built")
class SwitchDifferential(unittest.TestCase):
    # PYMC_SWITCH_SEEDS=200 for a deep run; the default keeps the full suite quick
    SEEDS = int(os.environ.get("PYMC_SWITCH_SEEDS", "20"))

    def setUp(self):
        original = vibrations.post_block_events
        vibrations.post_block_events = \
            lambda server, events, actor=None: server.__dict__.setdefault("game_events", []).extend(events)
        self.addCleanup(setattr, vibrations, "post_block_events", original)

    def tearDown(self):
        tech_features.reset()

    def _lockstep(self, script, label):
        worlds = (World(native=False), World(native=True))
        for step, (op, a, b) in enumerate(script):
            if op == "tick":
                for _ in range(a):
                    for w in worlds:
                        w.tick()
                    self._compare(worlds, label, step)
            else:
                for w in worlds:
                    _apply(w, op, a, b)
                self._compare(worlds, label, step)
        return _snapshot(worlds[0], SIZE), len(worlds[0].entities)

    def _compare(self, worlds, label, step):
        py, nat = worlds
        a, b = _snapshot(py, SIZE), _snapshot(nat, SIZE)
        if a != b:
            from world.rs.core import name_of
            diffs = [(i, name_of(x), name_of(y)) for i, (x, y) in enumerate(zip(a, b)) if x != y][:5]
            self.fail(f"{label}, step {step}: blocks differ {diffs}")
        self.assertEqual(len(py.entities), len(nat.entities), f"{label}, step {step}: primed TNT differs")
        events = [w.server.__dict__.pop("game_events", []) for w in worlds]
        self.assertEqual(*events, f"{label}, step {step}: game events differ")
        responses = [[p for kind, p in w.engine.drain_pending_effects() if kind == "shrieker_respond"] for w in worlds]
        self.assertEqual(*responses, f"{label}, step {step}: shrieker responses differ")

    def _scripts(self):
        for palette in (_piston_state, _random_state):
            for seed in range(self.SEEDS):
                yield f"{palette.__name__} seed {seed}", _script(seed, palette)
        for base in (_zero_tick_base, _tnt_duper_base):
            for seed in range(self.SEEDS // 2):
                yield f"{base.__name__} seed {seed}", _contraption_script(seed, base)

    def _check(self, key, value, vanilla_cache):
        changed = 0
        for label, script in self._scripts():
            if label not in vanilla_cache:
                tech_features.reset()
                vanilla_cache[label] = _final(script)
            vanilla = vanilla_cache[label]
            tech_features.set_value(key, value)
            if self._lockstep(script, f"{key}={value} {label}") != vanilla:
                changed += 1
        tech_features.reset()
        return changed

    def test_every_switch_engines_agree_and_switch_acts(self):
        vanilla = {}
        for key, value in SETTINGS:
            with self.subTest(switch=key, value=value):
                self.assertGreater(self._check(key, value, vanilla), 0, f"{key}={value} changed no circuit")

    def test_all_switches_off_together(self):
        for seed in range(self.SEEDS):
            for key in tech_features.FEATURES:
                tech_features.set_value(key, False)
            tech_features.set_value("max-chained-neighbor-updates", 16)
            self._lockstep(_script(seed, _piston_state), f"all off seed {seed}")

    def test_sculk_sensors(self):
        for seed in range(self.SEEDS * 4):
            self._lockstep(_sculk_script(seed), f"sculk seed {seed}")

    def test_switch_flipped_mid_run(self):
        """/techrule at runtime: both engines pick the new value up at the same step."""
        keys = list(tech_features.FEATURES)
        for seed in range(self.SEEDS):
            rng = random.Random(10_000 + seed)
            script = _script(seed, _piston_state)
            worlds = (World(native=False), World(native=True))
            for step, (op, a, b) in enumerate(script):
                if rng.random() < 0.1:
                    key = rng.choice(keys)
                    tech_features.set_value(key, not tech_features.enabled(key))
                if op == "tick":
                    for _ in range(a):
                        for w in worlds:
                            w.tick()
                        self._compare(worlds, f"flip seed {seed}", step)
                else:
                    for w in worlds:
                        _apply(w, op, a, b)
                    self._compare(worlds, f"flip seed {seed}", step)
            tech_features.reset()


if __name__ == "__main__":
    unittest.main()
