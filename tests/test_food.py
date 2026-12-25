"""Eating, drinking and hunger (vanilla 1.21.1 FoodData and LivingEntity.updatingUsingItem)."""

import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import handlers.play.item_use as item_use  # noqa: E402
import world.food as food  # noqa: E402
from protocol.data_types import read_varint, write_varint  # noqa: E402
from tools.block_audit import Auditor  # noqa: E402
from world.effects import EffectContainer, EffectInstance  # noqa: E402
from world.inventory import ItemStack  # noqa: E402

METADATA, STATUS, COOLDOWN = 0x58, 0x1F, 0x17


class Base(unittest.TestCase):
    def setUp(self):
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.addCleanup(self._ctx.__exit__, None, None, None)
        self.server, self.entities = self.a.world()
        self.server.gamerules = {}
        self.server.config = {"difficulty": "normal"}
        self.players = []
        self.server.get_online_players = lambda: self.players
        self.sounds = []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4, exclude=None):
            self.sounds.append((sound.split(":")[1], exclude))

        self.server.play_sound = play_sound
        for x in range(-9, 10):
            for z in range(-9, 10):
                self.a.put(self.server, x, 63, z, self.a.S("stone"))

    def player(self, item=None, count=1, gamemode="survival", slot=0, nbt=None, **values):
        conn = self.a.conn(None, gamemode=gamemode, pos=(0.5, 64.0, 0.5))
        conn.sent, conn.entity_id = [], len(self.players) + 1

        async def send_packet(pid, payload=b""):
            conn.sent.append((pid, bytes(payload)))

        conn.send_packet = send_packet
        conn.protocol_version, conn.version_handler = 767, None
        conn.tracked_players = set()
        conn.on_ground, conn.alive, conn.fall_start_y = True, True, 64.0
        conn.food, conn.saturation, conn.health = 10, 0.0, 20.0
        conn.exhaustion, conn.food_tick_timer = 0.0, 0
        conn.effects = EffectContainer()
        conn.max_health, conn.absorption = 20.0, 0.0
        conn.damage_cooldown_ticks, conn.last_damage_reason = 0, ""
        for key, value in values.items():
            setattr(conn, key, value)
        if item is not None:
            conn.inventory_obj.set_slot(slot, ItemStack("minecraft:" + item, count, nbt=nbt))
        self.players.append(conn)
        return conn

    def use(self, conn, hand=0):
        from handlers.play.effects import handle_use_item
        payload = write_varint(hand) + write_varint(1) + struct.pack(">ff", 0.0, 0.0)
        return self.a.run(handle_use_item(conn, payload, self.server))

    def ticks(self, conn, count):
        for _ in range(count):
            self.a.run(item_use.tick(conn, self.server))

    def eat(self, conn, hand=0, ticks=32):
        self.assertTrue(self.use(conn, hand))
        self.ticks(conn, ticks)

    def slot(self, conn, index=0):
        stack = conn.inventory_obj.get_slot(index)
        return None if stack is None or stack.is_empty else (stack.item_id.split(":")[1], stack.count)

    def flags(self, conn, entity):
        """The LivingEntity flags of the entity in the metadata packets sent to conn."""
        out = []
        for pid, payload in conn.sent:
            if pid == METADATA:
                eid, offset = read_varint(payload, 0)
                if eid == entity.entity_id and payload[offset] == 8:
                    out.append(payload[offset + 2])
        return out


class Eating(Base):
    def test_bread_takes_32_ticks(self):
        conn = self.player("bread", 3)
        self.eat(conn, ticks=31)
        self.assertEqual((conn.food, self.slot(conn)), (10, ("bread", 3)))
        self.ticks(conn, 1)
        self.assertEqual((conn.food, conn.saturation, self.slot(conn)), (15, 6.0, ("bread", 2)))
        self.assertIn((STATUS, struct.pack(">ib", conn.entity_id, 9)), conn.sent)
        self.assertIsNone(conn.using)
        self.assertIn(("entity.player.burp", None), self.sounds)

    def test_every_food(self):
        self.assertEqual(len(food.foods()), 41)
        for name, value in food.foods().items():
            if name in ("ominous_bottle", "chorus_fruit"):
                continue
            with self.subTest(name), mock.patch.object(item_use._rng, "random", lambda: 0.99):
                conn = self.player(name, food=0)
                self.eat(conn, ticks=40)
                self.assertEqual(conn.food, value["nutrition"])
                self.assertAlmostEqual(conn.saturation, min(value["saturation"], value["nutrition"]))
                left = value.get("using_converts_to") or {"honey_bottle": "glass_bottle"}.get(name)
                self.assertEqual(self.slot(conn), (left, 1) if left else None)

    def test_dried_kelp_is_quick(self):
        conn = self.player("dried_kelp")
        self.eat(conn, ticks=16)
        self.assertEqual(conn.food, 11)

    def test_full_player_eats_only_golden_apples(self):
        self.assertFalse(self.use(self.player("bread", food=20)))
        conn = self.player("golden_apple", food=20)
        self.eat(conn)
        self.assertEqual((conn.absorption, conn.effects.get("regeneration").amplifier), (4.0, 1))
        self.assertTrue(self.use(self.player("bread", food=20, gamemode="creative")))

    def test_creative_keeps_the_item(self):
        conn = self.player("mushroom_stew", gamemode="creative")
        self.eat(conn)
        self.assertEqual(self.slot(conn), ("mushroom_stew", 1))

    def test_release_other_slot_and_other_item_cancel(self):
        import handlers.play.blocks as hb
        from handlers.play.movement import _handle_held_item_slot
        from protocol.data_types import write_position

        def release(conn):
            self.a.run(hb._handle_block_dig(
                conn, write_varint(5) + write_position(0, 0, 0) + b"\0" + write_varint(0), self.server))

        def other_slot(conn):
            _handle_held_item_slot(conn, struct.pack(">h", 3))
            _handle_held_item_slot(conn, struct.pack(">h", 0))

        def other_item(conn):
            conn.inventory_obj.set_slot(0, ItemStack("minecraft:apple", 1))

        for cancel in (release, other_slot, other_item):
            with self.subTest(cancel.__name__):
                conn = self.player("bread")
                self.eat(conn, ticks=20)
                cancel(conn)
                self.ticks(conn, 40)
                self.assertEqual(conn.food, 10)
                self.assertEqual(self.flags(conn, conn), [1, 0])

    def test_off_hand_and_what_others_see(self):
        conn, other = self.player("carrot", slot=40), self.player()
        other.tracked_players.add(conn.entity_id)
        self.eat(conn, hand=1)
        self.assertEqual((conn.food, self.slot(conn, 40)), (13, None))
        self.assertEqual(self.flags(other, conn), [3, 0])

    def test_eating_sounds_skip_the_eater(self):
        conn = self.player("apple")
        self.eat(conn, ticks=31)
        self.assertEqual(self.sounds, [("entity.generic.eat", conn)] * 6)     # 24, 20, 16, 12, 8, 4 ticks left

    def test_chances(self):
        for roll, hungry in ((0.79, True), (0.81, False)):
            with mock.patch.object(item_use._rng, "random", lambda: roll):
                conn = self.player("rotten_flesh")
                self.eat(conn)
                self.assertEqual("hunger" in conn.effects, hungry)

    def test_honey_cures_poison_only(self):
        conn = self.player("honey_bottle", 2, food=20)
        conn.effects.add(EffectInstance("poison", 0, 999), conn)
        conn.effects.add(EffectInstance("wither", 0, 999), conn)
        self.eat(conn, ticks=39)
        self.assertIn("poison", conn.effects)
        self.ticks(conn, 1)
        self.assertEqual([e.effect for e in conn.effects.all()], ["wither"])
        self.assertEqual((self.slot(conn), self.slot(conn, 1)), (("honey_bottle", 1), ("glass_bottle", 1)))

    def test_drinks_take_time(self):
        conn = self.player("potion", nbt={"potion": "swiftness"}, food=20)
        self.eat(conn, ticks=31)
        self.assertNotIn("speed", conn.effects)
        self.ticks(conn, 1)
        self.assertEqual((conn.effects.get("speed").duration, self.slot(conn)), (3600, ("glass_bottle", 1)))
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:milk_bucket", 1))
        self.eat(conn)
        self.assertEqual((len(conn.effects), self.slot(conn)), (0, ("bucket", 1)))

    def test_ominous_bottle(self):
        conn = self.player("ominous_bottle", nbt={"ominous_bottle_amplifier": 2})
        self.eat(conn)
        omen = conn.effects.get("bad_omen")
        self.assertEqual((omen.amplifier, omen.duration, conn.food, self.slot(conn)), (2, 120000, 10, None))

    def test_suspicious_stew(self):
        from world.crafting import crafted_nbt, match_crafting_grid
        grid = ["minecraft:bowl", "minecraft:red_mushroom", "minecraft:poppy", "minecraft:brown_mushroom"]
        self.assertEqual(match_crafting_grid(grid, 2), ("minecraft:suspicious_stew", 1))
        self.assertIsNone(match_crafting_grid(grid[:3] + ["minecraft:red_mushroom"], 2))
        conn = self.player("suspicious_stew", nbt=crafted_nbt(grid, "minecraft:suspicious_stew"), food=20)
        self.eat(conn)
        self.assertEqual((conn.effects.get("night_vision").duration, self.slot(conn)), (100, ("bowl", 1)))

    def test_chorus_fruit(self):
        conn = self.player("chorus_fruit", 2, food=20)
        with mock.patch.object(item_use._rng, "random", lambda: 0.75), \
                mock.patch.object(item_use._rng, "randrange", lambda n: n - 1), \
                mock.patch("commands.vanilla.essentials.teleport", new_callable=mock.AsyncMock) as teleport:
            self.eat(conn)
        self.assertEqual(teleport.await_args.args[2:], (4.5, 64.0, 4.5))
        self.assertIn(COOLDOWN, [pid for pid, _ in conn.sent])
        self.assertFalse(self.use(conn))
        self.ticks(conn, 20)
        self.assertTrue(self.use(conn))

    def test_random_teleport_needs_room_and_dry_ground(self):
        self.assertEqual(item_use.landing_y(self.server, 0.5, 70.25, 0.5), 64.25)
        self.a.put(self.server, 0, 64, 0, self.a.S("water", level="0"))
        self.assertIsNone(item_use.landing_y(self.server, 0.5, 70.0, 0.5))
        self.a.put(self.server, 4, 65, 4, self.a.S("stone"))
        self.assertIsNone(item_use.landing_y(self.server, 4.5, 64.0, 4.5))


class Hunger(Base):
    def run_food(self, conn, count):
        damage = 0
        for _ in range(count):
            damage += food.tick(conn, self.server)
        return damage

    def test_exhaustion_costs_saturation_then_food(self):
        conn = self.player(food=15, saturation=1.0, exhaustion=8.5)
        self.run_food(conn, 1)
        self.assertEqual((conn.food, conn.saturation, conn.exhaustion), (15, 0.0, 4.5))
        self.run_food(conn, 5)
        self.assertEqual((conn.food, conn.exhaustion), (14, 0.5))

    def test_healing(self):
        conn = self.player(food=18, health=10.0)
        self.run_food(conn, 79)
        self.assertEqual(conn.health, 10.0)
        self.run_food(conn, 1)
        self.assertEqual((conn.health, conn.exhaustion), (11.0, 6.0))
        conn = self.player(food=20, saturation=20.0, health=10.0)
        self.run_food(conn, 10)
        self.assertEqual((conn.health, conn.exhaustion), (11.0, 6.0))
        for values, rules in ((dict(food=17), {}), (dict(food=20, saturation=9.0), {"naturalRegeneration": False})):
            self.server.gamerules = rules
            conn = self.player(health=10.0, **values)
            self.run_food(conn, 200)
            self.assertEqual(conn.health, 10.0)

    def test_starvation_by_difficulty(self):
        for level, health, damage in (("easy", 10.5, 1), ("easy", 10.0, 0), ("normal", 2.0, 1), ("normal", 1.0, 0),
                                      ("hard", 1.0, 1)):
            with self.subTest(level=level, health=health):
                self.server.config["difficulty"] = level
                self.assertEqual(self.run_food(self.player(food=0, health=health), 80), damage)

    def test_peaceful_fills_up(self):
        self.server.config["difficulty"] = "peaceful"
        conn = self.player(food=10, health=10.0, exhaustion=4.5)
        self.run_food(conn, 20)
        self.assertEqual((conn.food, conn.health), (12, 11.0))

    def walk(self, conn, dx, dy=0.0, on_ground=True):
        from handlers.play.movement import _handle_player_position
        payload = struct.pack(">ddd", conn.x + dx, conn.y + dy, conn.z) + bytes([on_ground])
        with mock.patch("handlers.play.chunks._schedule_chunk_stream_update"), \
                mock.patch("handlers.play.players.relay_player_movement", new_callable=mock.AsyncMock), \
                mock.patch("handlers.play.movement._notify_block_inside", new_callable=mock.AsyncMock):
            self.a.run(_handle_player_position(conn, payload, self.server))

    def test_moving(self):
        conn = self.player(sprinting=False)
        self.walk(conn, 1.0)
        self.assertEqual(conn.exhaustion, 0.0)
        conn.sprinting = True
        self.walk(conn, 1.0)
        self.assertAlmostEqual(conn.exhaustion, 0.1)
        self.walk(conn, 0.0, 0.42, on_ground=False)
        self.assertAlmostEqual(conn.exhaustion, 0.3)
        self.walk(conn, 1.0, 0.1, on_ground=False)              # in the air nothing is counted
        self.walk(conn, 50.0, 0.0, on_ground=True)              # a teleport neither
        self.assertAlmostEqual(conn.exhaustion, 0.3)
        conn = self.player(sprinting=True, gamemode="creative")
        self.walk(conn, 1.0)
        self.assertEqual(conn.exhaustion, 0.0)

    def test_swimming(self):
        for x in range(-1, 4):
            for y in (64, 65):
                self.a.put(self.server, x, y, 0, self.a.S("water", level="0"))
        conn = self.player(sprinting=False, on_ground=False)
        self.walk(conn, 1.0, on_ground=False)
        self.assertAlmostEqual(conn.exhaustion, 0.01)
        conn.sprinting = True
        self.walk(conn, 1.0, on_ground=False)
        self.assertAlmostEqual(conn.exhaustion, 0.02)

    def test_damage(self):
        from handlers.play.join import _damage_player
        self.assertEqual([food.damage_exhaustion("minecraft:" + t) for t in ("mob_attack", "fall", "starve")],
                         [0.1, 0.0, 0.0])
        conn = self.player()
        self.a.run(_damage_player(conn, 3.0, "仙人掌", self.server))
        self.assertEqual((conn.health, conn.exhaustion), (17.0, 0.1))
        conn = self.player(absorption=4.0)
        self.a.run(_damage_player(conn, 3.0, "仙人掌", self.server))
        self.assertEqual((conn.health, conn.absorption, conn.exhaustion), (20.0, 1.0, 0.0))

    def test_resistance_and_fire_resistance(self):
        from handlers.play.join import _damage_player
        for effect, reason, health in (("resistance", "仙人掌", 16.8), ("resistance", "饥饿", 16.0),
                                       ("fire_resistance", "岩浆", 20.0), ("fire_resistance", "仙人掌", 16.0)):
            with self.subTest(effect=effect, reason=reason):
                conn = self.player()
                conn.effects.add(EffectInstance(effect, 0, 100), conn)
                self.a.run(_damage_player(conn, 4.0, reason, self.server))
                self.assertAlmostEqual(conn.health, health)

    def test_absorption_does_not_refill(self):
        conn = self.player()
        conn.effects.add(EffectInstance("absorption", 3, 100), conn)
        self.assertEqual(conn.absorption, 16.0)
        conn.absorption = 5.0
        self.assertEqual(conn.effects.tick(conn), [])
        self.assertEqual(conn.absorption, 5.0)
        conn.absorption = 0.0
        self.assertEqual(conn.effects.tick(conn), ["absorption"])

    def test_hunger_effect(self):
        conn = self.player()
        conn.effects.add(EffectInstance("hunger", 2, 100), conn)
        for _ in range(100):
            conn.effects.tick(conn)
        self.assertAlmostEqual(conn.exhaustion, 1.5)

    def test_saved(self):
        import tempfile
        from world.storage import WorldStorage
        name = "00000000-0000-0000-0000-000000000001"
        data = {"food": 7, "saturation": 1.5, "exhaustion": 3.25, "food_tick_timer": 42}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(WorldStorage, "__init__", lambda s: None):
            storage = WorldStorage()
            storage.playerdata_dir = Path(folder)
            storage._get_playerdata_path = lambda player: Path(folder) / f"{player}.dat"
            storage._legacy_playerdata_path = lambda player: Path(folder) / f"{player}.json"
            storage.save_player_data(name, data)
            state = storage.load_player_data(name)
        self.assertEqual({key: state[key] for key in data}, data)

    def test_cake_needs_hunger(self):
        from world.block_behavior import CakeBehavior
        self.a.put(self.server, 0, 64, 2, self.a.S("cake", bites="0"))
        full, hungry = self.player(food=20), self.player(food=10)
        self.assertFalse(self.a.run(CakeBehavior.on_use(full, self.server, 0, 64, 2, 1, 0)))
        self.assertTrue(self.a.run(CakeBehavior.on_use(hungry, self.server, 0, 64, 2, 1, 0)))
        self.assertEqual((hungry.food, hungry.saturation), (12, 0.4))


if __name__ == "__main__":
    unittest.main()
