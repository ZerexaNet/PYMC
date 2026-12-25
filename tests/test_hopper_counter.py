"""漏斗计数器 (Carpet hopperCounters, 开关 hopper-counter 默认关闭) 与 /counter。"""

import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(__file__))

from test_native_engine import HAVE_NATIVE, _ContainerWorld  # noqa: E402
from world import hopper_counter, tech_features  # noqa: E402
from world.inventory import ItemStack  # noqa: E402


def _clear_counters():
    for counter in hopper_counter.COUNTERS.values():
        counter.counter.clear()
        counter.start_tick = -1


class _CounterWorld(_ContainerWorld):
    def setUp(self):
        super().setUp()
        _clear_counters()
        self.clock = SimpleNamespace(age=1000)
        self.w.server._time_manager = self.clock

    def tearDown(self):
        super().tearDown()
        tech_features.reset()
        _clear_counters()

    def tick(self, n):
        for _ in range(n):
            self.w.tick(1)
            self.clock.age += 1

    def counted(self, color):
        return dict(hopper_counter.COUNTERS[color].counter)

    def hopper_into(self, block, facing="east", **items):
        hopper = self.place(0, 0, 0, "hopper", "hopper", facing=facing)
        self.place(1, 0, 0, block)
        for slot, (item, count) in enumerate(items.items()):
            hopper.items[slot] = ItemStack(f"minecraft:{item}", count)
        return hopper


@unittest.skipUnless(HAVE_NATIVE, "native engine not built")
class HopperCounting(_CounterWorld, unittest.TestCase):
    def test_off_by_default_wool_is_just_a_block(self):
        self.assertFalse(tech_features.enabled("hopper-counter"))
        hopper = self.hopper_into("red_wool", stone=5)
        self.tick(40)
        self.assertEqual(self.count(hopper), 5)                 # nothing to push into
        self.assertEqual(self.counted("red"), {})

    def test_counts_and_destroys_everything_in_one_push(self):
        tech_features.set_value("hopper-counter", True)
        hopper = self.hopper_into("red_wool", stone=64, dirt=64, cobblestone=10, oak_log=64, sand=1)
        self.tick(1)
        self.assertTrue(all(s is None or s.is_empty for s in hopper.items))
        self.assertEqual(self.counted("red"), {"minecraft:stone": 64, "minecraft:dirt": 64,
                                               "minecraft:cobblestone": 10, "minecraft:oak_log": 64,
                                               "minecraft:sand": 1})
        self.assertEqual(hopper_counter.COUNTERS["red"].start_tick, 1000)

    def test_push_cooldown_paces_a_feed(self):
        """A counting push is a successful push: 8 game ticks cooldown, and the hopper still pulls after it."""
        tech_features.set_value("hopper-counter", True)
        top = self.place(0, 1, 0, "chest", "chest")
        top.items[0] = ItemStack("minecraft:stone", 5)
        self.hopper_into("lime_wool")
        self.tick(1)                                            # pulls one
        self.assertEqual((self.count(top), self.counted("lime")), (4, {}))
        self.tick(8)                                            # counts it and pulls the next one
        self.assertEqual((self.count(top), self.counted("lime")), (3, {"minecraft:stone": 1}))
        self.tick(8 * 10)
        self.assertEqual((self.count(top), self.counted("lime")), (0, {"minecraft:stone": 5}))

    def test_colours_are_separate_and_other_blocks_are_not_counters(self):
        tech_features.set_value("hopper-counter", True)
        self.hopper_into("blue_wool", stone=3)
        far = (5, 0, 0)
        hopper = self.place(*far, "hopper", "hopper", facing="east")
        self.place(far[0] + 1, 0, 0, "blue_carpet")
        hopper.items[0] = ItemStack("minecraft:stone", 3)
        self.tick(1)
        self.assertEqual(self.counted("blue"), {"minecraft:stone": 3})
        self.assertEqual(self.count(hopper), 3)                 # carpet: no counter, no container
        self.assertEqual(sum(c.total() for c in hopper_counter.COUNTERS.values()), 3)

    def test_facing_down_into_wool_counts(self):
        tech_features.set_value("hopper-counter", True)
        hopper = self.place(0, 0, 0, "hopper", "hopper", facing="down")
        self.place(0, -1, 0, "black_wool")
        hopper.items[0] = ItemStack("minecraft:redstone", 7)
        self.tick(1)
        self.assertEqual(self.counted("black"), {"minecraft:redstone": 7})

    def test_locked_hopper_does_not_count(self):
        tech_features.set_value("hopper-counter", True)
        hopper = self.hopper_into("red_wool", stone=5)
        self.place(0, -1, 0, "redstone_block")
        self.tick(20)
        self.assertEqual(self.count(hopper), 5)
        self.assertEqual(self.counted("red"), {})

    def test_switching_off_at_runtime_stops_counting(self):
        tech_features.set_value("hopper-counter", True)
        top = self.place(0, 1, 0, "chest", "chest")
        top.items[0] = ItemStack("minecraft:stone", 10)
        hopper = self.hopper_into("red_wool")
        self.tick(9)
        self.assertEqual(self.counted("red"), {"minecraft:stone": 1})
        tech_features.set_value("hopper-counter", False)
        self.tick(80)
        self.assertEqual(self.counted("red"), {"minecraft:stone": 1})
        self.assertEqual((self.count(top), self.count(hopper)), (0, 9))   # collects instead: wool takes nothing


class CounterFormat(unittest.TestCase):
    def setUp(self):
        _clear_counters()
        self.server = SimpleNamespace(_time_manager=SimpleNamespace(age=0))

    def tearDown(self):
        _clear_counters()

    def test_not_started_and_empty(self):
        c = hopper_counter.COUNTERS["white"]
        self.assertEqual(c.format(100), ["white hasn't started counting yet"])
        self.assertEqual(c.format(100, brief=True), ["white: -, -/h, - min"])
        c.reset(0)
        self.assertEqual(c.format(1200), ["No items for white yet (1.00 min.)"])
        self.assertEqual(hopper_counter.format_all(self.server), ["No items have been counted yet."])

    def test_items_rates_and_order(self):
        hopper_counter.add(self.server, 14, "minecraft:stone", 30)      # red: first item starts the clock at 0
        hopper_counter.add(self.server, 14, "minecraft:bone", 90)
        hopper_counter.add(self.server, 0, "minecraft:string", 1)
        lines = hopper_counter.COUNTERS["red"].format(36000)              # half an hour
        self.assertEqual(lines, ["Items for red (30.00 min), total: 120, (240.0/h):",
                                 "- bone: 90, 180.0/h",
                                 "- stone: 30, 60.0/h"])
        self.assertEqual(hopper_counter.COUNTERS["red"].format(36000, brief=True), ["red: 120, 240/h, 30.0 min"])
        self.server._time_manager.age = 36000
        self.assertEqual(hopper_counter.format_all(self.server),
                         ["Items for white (30.00 min), total: 1, (2.0/h):", "- string: 1, 2.0/h", "",
                          *lines])

    def test_reset_keeps_clock_running_reset_all_fresh_stops_it(self):
        hopper_counter.add(self.server, 3, "minecraft:stone", 5)
        self.server._time_manager.age = 500
        hopper_counter.reset_all(self.server)
        self.assertEqual(hopper_counter.COUNTERS["light_blue"].start_tick, 500)
        self.assertEqual(hopper_counter.COUNTERS["light_blue"].total(), 0)
        hopper_counter.reset_all(self.server, fresh=True)
        self.assertEqual(hopper_counter.COUNTERS["light_blue"].start_tick, -1)


class CounterCommand(unittest.TestCase):
    def setUp(self):
        _clear_counters()
        from commands.vanilla import counter
        manager = SimpleNamespace(registered=[])
        manager.register = manager.registered.append
        counter.register(manager)
        self.cmd = manager.registered[0]
        self.server = SimpleNamespace(_time_manager=SimpleNamespace(age=0))

    def tearDown(self):
        tech_features.reset()
        _clear_counters()

    def run_cmd(self, line):
        replies = []

        async def reply(text):
            replies.append(text)
        ctx = SimpleNamespace(arguments={"_raw_tokens": line.split()}, server=self.server, reply=reply)
        result = asyncio.run(self.cmd._execute_func(ctx))
        return result, replies

    def test_needs_the_switch(self):
        from commands.framework import FAILURE
        result, replies = self.run_cmd("counter")
        self.assertEqual(result, FAILURE)
        self.assertIn("/techrule hopper-counter true", replies[0])

    def test_query_reset_and_realtime(self):
        from commands.framework import SUCCESS, FAILURE
        tech_features.set_value("hopper-counter", True)
        hopper_counter.add(self.server, 5, "minecraft:stone", 12)
        self.server._time_manager.age = 72000
        self.assertEqual(self.run_cmd("counter lime"),
                         (SUCCESS, ["Items for lime (60.00 min), total: 12, (12.0/h):", "- stone: 12, 12.0/h"]))
        self.assertEqual(self.run_cmd("counter")[1][0], "Items for lime (60.00 min), total: 12, (12.0/h):")
        result, lines = self.run_cmd("counter lime realtime")
        self.assertEqual(result, SUCCESS)
        self.assertIn(" - real time)", lines[0])
        self.assertEqual(self.run_cmd("counter lime reset"), (SUCCESS, ["Restarted lime counter"]))
        self.assertEqual(hopper_counter.COUNTERS["lime"].total(), 0)
        self.assertEqual(hopper_counter.COUNTERS["lime"].start_tick, 72000)
        self.assertEqual(self.run_cmd("counter reset"), (SUCCESS, ["Restarted all counters"]))
        self.assertEqual(self.run_cmd("counter purple_ish")[0], FAILURE)

    def test_switch_listed_off_and_not_a_disabled_vanilla_feature(self):
        self.assertIn("hopper-counter", tech_features.names())
        self.assertIs(tech_features.default("hopper-counter"), False)
        tech_features.set_value("hopper-counter", "true")
        self.assertEqual(tech_features.disabled_features(), [])
        from config import DEFAULT_CONFIG
        self.assertIs(DEFAULT_CONFIG["hopper-counter"], False)


if __name__ == "__main__":
    unittest.main()
