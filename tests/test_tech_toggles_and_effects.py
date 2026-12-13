"""生电特性开关（两态）与药水效果系统。"""

import unittest
from types import SimpleNamespace

from rs_harness import World, S
from world import tech_features
from world.effects import (
    EffectContainer, EffectInstance, effect_id, potion_effects,
)


class TechToggles(unittest.TestCase):
    def tearDown(self):
        tech_features.reset()

    def test_defaults_are_vanilla(self):
        self.assertEqual(tech_features.disabled_features(), [])
        from config import DEFAULT_CONFIG
        for key in tech_features.FEATURES:
            self.assertIs(DEFAULT_CONFIG[key], True, key)

    def test_quasi_connectivity_off(self):
        tech_features.set_feature("quasi-connectivity", False)
        w = World()
        w.set(0, 64, 0, S("piston", facing="east"))
        w.set(0, 65, 0, S("glass"))
        w.set(0, 65, 1, S("redstone_block"))
        w.set(-1, 64, 0, S("dirt"))          # 方块更新
        w.tick(3)
        self.assertEqual(w.props(0, 64, 0)["extended"], "false")
        # 发射器同样失去准连接
        w = World()
        w.set(0, 64, 0, S("dispenser", facing="east"))
        w.set(0, 65, 0, S("glass"))
        w.set(0, 66, 0, S("redstone_block"))
        w.set(-1, 64, 0, S("dirt"))
        self.assertEqual(w.props(0, 64, 0)["triggered"], "false")

    def test_bud_off_rechecks_nearby_pistons(self):
        tech_features.set_feature("bud-switch", False)
        w = World()
        w.set(0, 64, 0, S("piston", facing="east"))
        w.set(0, 65, 0, S("glass"))
        w.set(0, 65, 1, S("redstone_block"))  # 准连接充能，但活塞没收到更新
        w.tick(3)
        # BUD 关闭后，邻近更新会让活塞重新检查：放置红石块的更新已触发
        self.assertEqual(w.props(0, 64, 0)["extended"], "true")
        w.set(0, 65, 1, S("air"))
        w.tick(3)
        self.assertEqual(w.props(0, 64, 0)["extended"], "false")  # 不再憋住

    def test_zero_tick_off_uses_normal_retraction(self):
        tech_features.set_feature("zero-tick-piston", False)
        w = World()
        w.set(0, 64, 0, S("sticky_piston", facing="east"))
        w.set(1, 64, 0, S("gold_block"))
        level = w.engine.level
        chunk = w.storage.load_generated_chunk(0, 0)
        level.game_time += 1
        chunk[128][1][0] = S("redstone_block")
        level._chunks.clear()
        piston = level.block(w.get(0, 64, 0))
        piston.check_if_extend(level, (0, 64, 0), w.get(0, 64, 0))
        level.run_block_events()
        chunk[128][1][0] = 0
        level._chunks.clear()
        piston.check_if_extend(level, (0, 64, 0), w.get(0, 64, 0))
        self.assertNotIn(2, [event[2] for event in level._events])   # 不会 0t 快速收回 (等推出完成再收回)

    def _tnt_duper(self):
        w = World()
        w.set(0, 65, 0, S("sticky_piston", facing="east"))
        w.set(1, 65, 0, S("slime_block"))
        w.set(3, 65, 1, S("stone"))
        w.set(2, 65, 1, S("dead_tube_coral_wall_fan", facing="west"))
        w.set(1, 65, 1, S("tnt"))
        w.poke(0, 65, 1, S("redstone_block"))
        w.set(0, 66, 0, S("redstone_block"))
        w.tick(4)
        return w

    def test_tnt_duplication_on_and_off(self):
        w = self._tnt_duper()
        self.assertEqual(w.name(2, 65, 1), "tnt")
        self.assertEqual([e.kind for e in w.entities], ["tnt"])
        tech_features.set_feature("tnt-duplication", False)
        w = self._tnt_duper()
        self.assertEqual([e.kind for e in w.entities], ["tnt"])  # 点燃的那份还在
        self.assertNotEqual(w.name(2, 65, 1), "tnt")             # 但不再复制出方块

    def _push(self, block, **props):
        w = World()
        w.set(0, 64, 0, S("piston", facing="east"))
        w.set(1, 64, 0, S(block, **props))
        w.set(0, 64, 1, S("redstone_block"))
        w.tick(3)
        return w

    def test_rail_carpet_gravity_push_toggles(self):
        # 开（默认）：可被推动
        self.assertEqual(self._push("rail").name(2, 64, 0), "rail")
        self.assertEqual(self._push("red_carpet").name(2, 64, 0), "red_carpet")
        self.assertEqual(self._push("sand").name(2, 64, 0), "sand")
        # 关：推动即破坏，不再复制
        tech_features.set_feature("rail-duplication", False)
        self.assertEqual(self._push("rail").name(2, 64, 0), "air")
        tech_features.set_feature("carpet-duping", False)
        self.assertEqual(self._push("red_carpet").name(2, 64, 0), "air")
        tech_features.set_feature("gravity-block-duping", False)
        self.assertEqual(self._push("sand").name(2, 64, 0), "air")

    def test_disabled_toggle_keeps_native_engine(self):
        """关闭开关不再强制回退 Python 引擎: C++ 引擎也实现了全部开关。"""
        from world.rs.native import NativeRedstoneEngine, create_engine, native_available
        if not native_available():
            self.skipTest("native engine not built")
        tech_features.set_feature("tnt-duplication", False)
        w = World()
        self.assertIsInstance(create_engine(w.server), NativeRedstoneEngine)


def target(health=20.0, **kw):
    base = dict(health=health, max_health=20.0, food=20,
                saturation=5.0, absorption=0.0, undead=False)
    base.update(kw)
    return SimpleNamespace(**base)


class PotionEffects(unittest.TestCase):
    def test_registry_ids(self):
        self.assertEqual(effect_id("speed"), 0)
        self.assertEqual(effect_id("minecraft:poison"), 18)
        self.assertIsNone(effect_id("nope"))

    def test_potion_mapping_long_strong(self):
        (inst,) = potion_effects("long_swiftness")
        self.assertEqual((inst.effect, inst.amplifier, inst.duration), ("speed", 0, 480 * 20))
        (inst,) = potion_effects("strong_swiftness")
        self.assertEqual((inst.effect, inst.amplifier, inst.duration), ("speed", 1, 90 * 20))
        turtle = potion_effects("turtle_master")
        self.assertEqual([(i.effect, i.amplifier) for i in turtle],
                         [("slowness", 3), ("resistance", 2)])
        self.assertEqual(potion_effects("awkward"), [])
        (inst,) = potion_effects("swiftness", scale=0.25)   # 滞留
        self.assertEqual(inst.duration, 180 * 20 // 4)

    def test_stacking_rules(self):
        c = EffectContainer()
        t = target()
        c.add(EffectInstance("speed", 0, 100), t)
        c.add(EffectInstance("speed", 0, 50), t)     # 同级更短：不刷新
        self.assertEqual(c.get("speed").duration, 100)
        c.add(EffectInstance("speed", 0, 200), t)    # 同级更长：刷新
        self.assertEqual(c.get("speed").duration, 200)
        c.add(EffectInstance("speed", 1, 40), t)     # 高等级覆盖，旧的 hidden
        self.assertEqual(c.get("speed").amplifier, 1)
        for _ in range(40):
            c.tick(t)
        self.assertEqual(c.get("speed").amplifier, 0)  # hidden 恢复
        self.assertEqual(c.get("speed").duration, 200)
        # 低等级存为 hidden
        c.add(EffectInstance("strength", 1, 20), t)
        c.add(EffectInstance("strength", 0, 500), t)
        self.assertEqual(c.get("strength").amplifier, 1)
        for _ in range(20):
            c.tick(t)
        self.assertEqual((c.get("strength").amplifier, c.get("strength").duration), (0, 500))

    def test_expiry_and_clear(self):
        c = EffectContainer()
        t = target()
        c.add(EffectInstance("night_vision", 0, 3), t)
        ended = []
        for _ in range(3):
            ended += c.tick(t)
        self.assertEqual(ended, ["night_vision"])
        self.assertNotIn("night_vision", c)
        c.add(EffectInstance("speed", 0, 100), t)
        self.assertEqual(c.clear(), ["speed"])       # 牛奶
        self.assertEqual(len(c), 0)

    def test_periodic_effects(self):
        t = target(health=10.0)
        c = EffectContainer()
        c.add(EffectInstance("regeneration", 0, 200), t)
        for _ in range(100):
            c.tick(t)
        self.assertEqual(t.health, 12.0)             # 每 50 tick +1
        t = target(health=3.0)
        c = EffectContainer()
        c.add(EffectInstance("poison", 0, 500), t)
        for _ in range(200):
            c.tick(t)
        self.assertEqual(t.health, 1.0)              # 中毒不致死
        t = target(health=3.0)
        c = EffectContainer()
        c.add(EffectInstance("wither", 0, 500), t)
        for _ in range(200):
            c.tick(t)
        self.assertEqual(t.health, 0.0)              # 凋零致死

    def test_instant_effects_and_undead(self):
        t = target(health=10.0)
        c = EffectContainer()
        c.add(EffectInstance("instant_health", 1, 0), t)
        self.assertEqual(t.health, 18.0)             # 治疗 II = +8
        self.assertEqual(len(c), 0)                  # 瞬间效果不进容器
        c.add(EffectInstance("instant_damage", 0, 0), t)
        self.assertEqual(t.health, 14.0)
        zombie = target(health=10.0, undead=True)
        c.add(EffectInstance("instant_health", 0, 0), zombie)
        self.assertEqual(zombie.health, 6.0)         # 亡灵反转

    def test_attribute_modifiers(self):
        c = EffectContainer()
        t = target()
        c.add(EffectInstance("speed", 1, 100), t)    # 速度 II: +40%
        self.assertAlmostEqual(c.modifier_total("movement_speed", 0.1), 0.14)
        c.add(EffectInstance("strength", 0, 100), t)
        self.assertEqual(c.modifier_total("attack_damage", 1.0), 4.0)
        c.add(EffectInstance("weakness", 0, 100), t)
        self.assertEqual(c.modifier_total("attack_damage", 1.0), 0.0)


if __name__ == "__main__":
    unittest.main()
