"""
全方块审计回归 (tools/block_audit.py) plus the block breaking fixes it found:
vanilla hardness (instant / unbreakable blocks), wall variant drops, and
doors / beds / tall plants losing both halves with exactly one drop.

The matrix test only lets the audit get better: a block may lose issue
codes but never gain one. After fixing blocks, refresh the baseline with
    python tests/test_block_audit.py --update-baseline
"""

import json
import struct
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor, issue_counts  # noqa: E402
from world.rs.native import native_available  # noqa: E402

BASELINE = Path(__file__).resolve().parent / "data" / "block_audit_baseline.json"


def issues_by_code(rows) -> dict[str, list[str]]:
    out: dict[str, set] = {}
    for row in rows:
        for issue in row["issues"]:
            out.setdefault(issue.split(":")[0], set()).add(row["block"])
    return {code: sorted(blocks) for code, blocks in sorted(out.items())}


class BlockAuditMatrixTests(unittest.TestCase):
    rows = None

    @classmethod
    def setUpClass(cls):
        cls.rows = Auditor().audit()

    def test_every_block_audited(self):
        self.assertEqual(len(self.rows), 1060)

    def test_no_block_gets_worse(self):
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        current = issues_by_code(self.rows)
        for code, blocks in current.items():
            allowed = set(baseline.get(code, []))
            new = sorted(set(blocks) - allowed)
            detail = [i for row in self.rows if row["block"] in new for i in row["issues"] if i.startswith(code + ":")]
            self.assertEqual(new, [], f"new {code} issues: {new} {detail[:20]}")

    def test_breaking_matches_vanilla(self):
        counts = issue_counts(self.rows)
        for code in ("H0", "H-", "H", "D", "D2", "L", "LX"):
            detail = [(row["block"], i) for row in self.rows for i in row["issues"] if i.startswith(code + ":")]
            self.assertEqual(counts[code], 0, f"{code}: {detail[:20]}")


class _Base(unittest.TestCase):
    native = False

    def setUp(self):
        if self.native and not native_available():
            self.skipTest("native engine not built")
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def drops_after(self, states, break_at, tool=None, gamemode="survival", status=None):
        server, entities = self.a.world()
        for pos, state in states.items():
            self.a.put(server, *pos, state)
        if status is None:
            self.a.dig(server, break_at, tool, gamemode)
        else:
            import handlers.play.blocks as hb
            x, y, z = break_at
            conn = self.a.conn(tool, gamemode=gamemode, pos=(x + 0.5, y, z - 2.5))
            packed = ((x & 0x3FFFFFF) << 38) | ((z & 0x3FFFFFF) << 12) | (y & 0xFFF)
            self.a.run(hb._handle_block_dig(conn, bytes([status]) + struct.pack(">q", packed) + bytes([1, 1]),
                                            server))
        drops = Counter()
        for entity in entities:
            drops[entity.item_name.split(":")[-1]] += entity.count
        left = {pos: self.a.name_of(self.a.get(server, *pos)).split(":")[-1] for pos in states}
        return left, dict(drops)


class HardnessTests(_Base):
    def test_instant_blocks_break_on_start_destroy_in_survival(self):
        # the client sends only START_DESTROY for blocks with destroy time 0
        for name in ("redstone_wire", "repeater", "comparator", "tripwire", "dead_bush", "tube_coral"):
            left, _ = self.drops_after({(0, 64, 0): self.a.S(name)}, (0, 64, 0), status=0)
            self.assertEqual(left[(0, 64, 0)], "air", name)

    def test_unbreakable_blocks_stay(self):
        for name in ("end_portal", "nether_portal", "end_gateway", "light", "chain_command_block",
                     "repeating_command_block", "structure_block", "jigsaw", "bedrock"):
            left, drops = self.drops_after({(0, 64, 0): self.a.S(name)}, (0, 64, 0), "minecraft:netherite_pickaxe")
            self.assertEqual(left[(0, 64, 0)], name, name)
            self.assertEqual(drops, {})

    def test_reinforced_deepslate_breaks_without_drops(self):
        left, drops = self.drops_after({(0, 64, 0): self.a.S("reinforced_deepslate")}, (0, 64, 0),
                                       "minecraft:netherite_pickaxe")
        self.assertEqual(left[(0, 64, 0)], "air")
        self.assertEqual(drops, {})


class WallVariantDropTests(_Base):
    def test_wall_variants_drop_the_floor_item(self):
        cases = {"wall_torch": "torch", "soul_wall_torch": "soul_torch", "redstone_wall_torch": "redstone_torch",
                 "spruce_wall_sign": "spruce_sign", "oak_wall_hanging_sign": "oak_hanging_sign",
                 "white_wall_banner": "white_banner", "skeleton_wall_skull": "skeleton_skull",
                 "zombie_wall_head": "zombie_head"}
        for wall, item in cases.items():
            _, drops = self.drops_after({(0, 64, 0): self.a.S(wall)}, (0, 64, 0), "minecraft:diamond_axe")
            self.assertEqual(drops, {item: 1}, wall)

    def test_coral_wall_fan_needs_silk_touch_like_the_floor_fan(self):
        _, drops = self.drops_after({(0, 64, 0): self.a.S("tube_coral_wall_fan")}, (0, 64, 0))
        self.assertEqual(drops, {})

    def test_piston_head_drops_nothing(self):
        _, drops = self.drops_after({(0, 64, 0): self.a.S("piston_head")}, (0, 64, 0), "minecraft:diamond_pickaxe")
        self.assertNotIn("piston_head", drops)


class TwoPartBlockTests(_Base):
    def pair(self, name, prop, first, second, offset, **extra):
        from world.placement import with_props
        base = self.a.S(name)
        p0 = (0, 64, 0)
        p1 = (offset[0], 64 + offset[1], offset[2])
        return p0, p1, {p0: with_props(base, **{prop: first}, **extra),
                        p1: with_props(base, **{prop: second}, **extra)}

    CASES = (("oak_door", "half", "lower", "upper", (0, 1, 0), {}),
             ("sunflower", "half", "lower", "upper", (0, 1, 0), {}),
             ("tall_grass", "half", "lower", "upper", (0, 1, 0), {}),
             ("pitcher_plant", "half", "lower", "upper", (0, 1, 0), {}),
             ("white_bed", "part", "foot", "head", (0, 0, -1), {"facing": "north"}),
             ("red_bed", "part", "foot", "head", (1, 0, 0), {"facing": "east"}))

    def test_either_half_removes_both_and_drops_one(self):
        for name, prop, first, second, offset, extra in self.CASES:
            for which in (0, 1):
                p0, p1, states = self.pair(name, prop, first, second, offset, **extra)
                left, drops = self.drops_after(states, (p0, p1)[which])
                self.assertEqual(left, {p0: "air", p1: "air"}, (name, which))
                expected = {} if name == "tall_grass" else {name: 1}   # tall grass drops seeds by chance
                if name == "tall_grass":
                    drops.pop("wheat_seeds", None)
                self.assertEqual(drops, expected, (name, which))

    def test_creative_breaks_both_without_drops(self):
        for name, prop, first, second, offset, extra in self.CASES:
            for which in (0, 1):
                p0, p1, states = self.pair(name, prop, first, second, offset, **extra)
                left, drops = self.drops_after(states, (p0, p1)[which], gamemode="creative")
                self.assertEqual(left, {p0: "air", p1: "air"}, (name, which))
                self.assertEqual(drops, {}, (name, which))

    def test_iron_door_needs_a_pickaxe_for_either_half(self):
        for which in (0, 1):
            p0, p1, states = self.pair("iron_door", "half", "lower", "upper", (0, 1, 0))
            _, drops = self.drops_after(states, (p0, p1)[which])
            self.assertEqual(drops, {}, which)
            p0, p1, states = self.pair("iron_door", "half", "lower", "upper", (0, 1, 0))
            _, drops = self.drops_after(states, (p0, p1)[which], "minecraft:iron_pickaxe")
            self.assertEqual(drops, {"iron_door": 1}, which)


class NativeTwoPartBlockTests(TwoPartBlockTests):
    native = True


def update_baseline():
    rows = Auditor().audit()
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(json.dumps(issues_by_code(rows), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(issue_counts(rows)))


if __name__ == "__main__":
    if "--update-baseline" in sys.argv:
        update_baseline()
    else:
        unittest.main()
