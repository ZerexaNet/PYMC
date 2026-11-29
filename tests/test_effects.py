"""Status effects: update rules, packets, ticking, and the rules other code uses."""

import asyncio
import unittest

from protocol.data_types import read_varint
from world import effects as fx


class _Conn:
    def __init__(self):
        self.username, self.entity_id, self.protocol_version = "Steve", 42, 767
        self.version_handler = None
        self.health, self.food, self.saturation = 10.0, 10, 0.0
        self.sent = []

    async def send_packet(self, pid, payload):
        self.sent.append((pid, payload))


def run(coro):
    return asyncio.run(coro)


class GiveTests(unittest.TestCase):

    def test_packet_layout(self):
        conn = _Conn()
        run(fx.give(conn, "minecraft:haste", 600, 1))
        pid, payload = conn.sent[-1]
        self.assertEqual(pid, 0x76)
        entity, o = read_varint(payload, 0)
        effect, o = read_varint(payload, o)
        amplifier, o = read_varint(payload, o)
        duration, o = read_varint(payload, o)
        self.assertEqual((entity, effect, amplifier, duration), (42, 2, 1, 600))
        self.assertEqual(payload[o], fx.FLAG_PARTICLES | fx.FLAG_ICON)
        self.assertEqual(len(payload), o + 1)

    def test_weaker_or_shorter_effect_does_not_replace(self):
        conn = _Conn()
        run(fx.give(conn, "speed", 600, 2))
        self.assertFalse(run(fx.give(conn, "speed", 6000, 1)))      # weaker
        self.assertFalse(run(fx.give(conn, "speed", 100, 2)))       # same level, shorter
        self.assertTrue(run(fx.give(conn, "speed", 1200, 2)))       # same level, longer
        self.assertTrue(run(fx.give(conn, "speed", 20, 3)))         # stronger
        self.assertEqual(fx.level(conn, "speed"), 4)

    def test_unknown_effect(self):
        with self.assertRaises(ValueError):
            run(fx.give(_Conn(), "flying", 100, 0))

    def test_instant_health_heals_at_once(self):
        conn = _Conn()
        run(fx.give(conn, "instant_health", 1, 1))                  # 4 << 1 = 8
        self.assertEqual(conn.health, 18.0)
        self.assertEqual(fx.active(conn), {})

    def test_remove_and_clear_send_removals(self):
        conn = _Conn()
        run(fx.give(conn, "speed", 100, 0))
        run(fx.give(conn, "haste", 100, 0))
        self.assertEqual(run(fx.clear(conn)), 2)
        self.assertEqual([pid for pid, _ in conn.sent[-2:]], [0x43, 0x43])
        self.assertFalse(run(fx.remove(conn, "speed")))


class TickTests(unittest.TestCase):

    def test_duration_runs_out(self):
        conn = _Conn()
        run(fx.give(conn, "night_vision", 3, 0))
        for t in range(3):
            run(fx.tick(conn, None, t + 1))
        self.assertEqual(fx.active(conn), {})
        self.assertEqual(conn.sent[-1][0], 0x43)

    def test_infinite_never_runs_out(self):
        conn = _Conn()
        run(fx.give(conn, "night_vision", fx.INFINITE, 0))
        for t in range(500):
            run(fx.tick(conn, None, t + 1))
        self.assertEqual(fx.level(conn, "night_vision"), 1)

    def test_regeneration_rate(self):
        conn = _Conn()
        run(fx.give(conn, "regeneration", 1000, 1))                # every 50 >> 1 = 25 ticks
        for t in range(1, 101):
            run(fx.tick(conn, None, t))
        self.assertEqual(conn.health, 14.0)

    def test_saturation(self):
        conn = _Conn()
        run(fx.give(conn, "saturation", 2, 0))
        run(fx.tick(conn, None, 1))
        self.assertEqual(conn.food, 11)


class RuleTests(unittest.TestCase):

    def test_resistance_and_fire_resistance(self):
        conn = _Conn()
        run(fx.give(conn, "resistance", 100, 1))                   # level 2: -40 %
        self.assertAlmostEqual(fx.damage_taken(conn, 10.0, "zombie"), 6.0)
        self.assertEqual(fx.damage_taken(conn, 10.0, "虚空"), 10.0)  # bypasses resistance
        run(fx.give(conn, "fire_resistance", 100, 0))
        self.assertEqual(fx.damage_taken(conn, 4.0, "岩浆"), 0.0)

    def test_resistance_v_is_immunity(self):
        conn = _Conn()
        run(fx.give(conn, "resistance", 100, 4))
        self.assertEqual(fx.damage_taken(conn, 10.0, "zombie"), 0.0)

    def test_falling(self):
        conn = _Conn()
        self.assertEqual(fx.fall_damage(conn, 10.0), 7.0)
        run(fx.give(conn, "jump_boost", 100, 1))
        self.assertEqual(fx.fall_damage(conn, 10.0), 5.0)
        run(fx.give(conn, "slow_falling", 100, 0))
        self.assertEqual(fx.fall_damage(conn, 50.0), 0.0)

    def test_strength_and_weakness(self):
        from world.combat_rules import melee_damage
        conn = _Conn()
        run(fx.give(conn, "strength", 100, 1))
        self.assertEqual(fx.attack_bonus(conn), 6.0)
        self.assertAlmostEqual(melee_damage(None, 0.0, 1.0, False, fx.attack_bonus(conn)), 7.0)
        conn2 = _Conn()
        run(fx.give(conn2, "weakness", 100, 0))
        self.assertEqual(melee_damage(None, 0.0, 1.0, False, fx.attack_bonus(conn2)), 0.0)

    def test_haste_and_fatigue_change_mining(self):
        from world.mining import destroy_progress
        base = destroy_progress("minecraft:stone", None)
        self.assertAlmostEqual(destroy_progress("minecraft:stone", None, haste_level=2), base * 1.4)
        self.assertAlmostEqual(destroy_progress("minecraft:stone", None, fatigue_level=1), base * 0.3)

    def test_water_breathing(self):
        conn = _Conn()
        self.assertFalse(fx.breathes_underwater(conn))
        run(fx.give(conn, "conduit_power", 100, 0))
        self.assertTrue(fx.breathes_underwater(conn))


class SaveTests(unittest.TestCase):

    def test_round_trip_through_vanilla_playerdata(self):
        from world.storage import player_nbt_to_state, player_state_to_nbt
        conn = _Conn()
        run(fx.give(conn, "speed", 1200, 2, particles=False))
        run(fx.give(conn, "haste", fx.INFINITE, 1))
        from protocol.nbt import decode_nbt, encode_nbt
        raw = encode_nbt(player_state_to_nbt({"active_effects": fx.to_save(conn)}), with_type=True, root_name="")
        from world.level_data import _plain
        nbt = _plain(decode_nbt(raw, 0, with_type=True, with_name=True)[0])   # as load_player_data does
        self.assertEqual({e["id"] for e in nbt["active_effects"]}, {"minecraft:speed", "minecraft:haste"})
        state = player_nbt_to_state(nbt)
        back = _Conn()
        fx.from_save(back, state["active_effects"])
        self.assertEqual(back.effects["speed"].amplifier, 2)
        self.assertEqual(back.effects["speed"].duration, 1200)
        self.assertFalse(back.effects["speed"].particles)
        self.assertEqual(back.effects["haste"].duration, fx.INFINITE)


class ArgumentTests(unittest.TestCase):

    def test_effect_names_are_registry_ids(self):
        from commands.arguments import EFFECT_NAMES, parse_effect_name
        self.assertEqual(EFFECT_NAMES["speed"], 0)
        self.assertEqual(EFFECT_NAMES["haste"], 2)
        self.assertEqual(EFFECT_NAMES["infested"], 38)
        self.assertEqual(parse_effect_name("minecraft:Haste"), "minecraft:haste")
        with self.assertRaises(ValueError):
            parse_effect_name("minecraft:not_an_effect")


if __name__ == "__main__":
    unittest.main()
