"""Arrows, bows and the equipment of mobs (vanilla 1.21.1), arrows on blocks with both redstone engines."""

import datetime
import math
import random
import struct
import sys
import unittest
from itertools import count
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import handlers.play.item_use as item_use  # noqa: E402
import world.arrows as arrows  # noqa: E402
import world.mob_equipment as eq  # noqa: E402
from protocol.data_types import read_varint, write_position, write_varint  # noqa: E402
from tools.block_audit import Auditor  # noqa: E402
from world import monsters  # noqa: E402
from world.animals import run_events  # noqa: E402
from world.block_shapes import collision_boxes, raycast  # noqa: E402
from world.effects import EffectContainer  # noqa: E402
from world.entities import EntityManager, MobEntity  # noqa: E402
from world.entity_nbt import load_mob, save  # noqa: E402
from world.inventory import ItemStack  # noqa: E402
from world.snbt import parse_compound, to_snbt  # noqa: E402

VELOCITY, METADATA, GAME_EVENT, REMOVE = 0x5A, 0x58, 0x22, 0x42


def stack(name, amount=1, **nbt):
    return ItemStack("minecraft:" + name, amount, nbt=nbt)


class Base(unittest.TestCase):
    native = False

    def setUp(self):
        from world.block_behavior import container_manager
        saved = dict(container_manager.containers)
        self.addCleanup(lambda: (container_manager.containers.clear(), container_manager.containers.update(saved)))
        self.a = Auditor(native=self.native)
        ctx = self.a.patched()
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.server, _ = self.a.world()
        self.server.gamerules, self.server.config = {}, {"difficulty": "normal"}
        self.server.weather, self.server.world_time = "clear", 18000
        self.server._pending_entity_spawns = []
        self.players, ids = [], count(100)
        self.server.get_next_entity_id = lambda: next(ids)
        self.server.get_online_players = lambda: self.players
        with mock.patch("world.ai_native.NativeMobAiEngine", side_effect=OSError):
            self.manager = self.server.entity_manager = EntityManager(self.server)
        self.sounds = []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4, exclude=None):
            self.sounds.append(sound.split(":")[1])
        self.server.play_sound = play_sound
        for x in range(-4, 30):
            for z in range(-4, 5):
                self.a.put(self.server, x, 63, z, self.a.S("stone"))

    def put(self, pos, name, **props):
        self.a.put(self.server, *pos, self.a.S(name, **props))

    def props(self, pos):
        name, props = self.a.blocks_of[self.a.get(self.server, *pos)]
        return name.split(":")[1], props

    def player(self, x=0.5, z=0.5, gamemode="survival", items=(), name="Steve"):
        conn = self.a.conn(None, gamemode=gamemode, pos=(x, 64.0, z))
        conn.sent, conn.entity_id, conn.username = [], len(self.players) + 1, name

        async def send_packet(pid, payload=b""):
            conn.sent.append((pid, bytes(payload)))
        conn.send_packet = send_packet
        conn.protocol_version, conn.version_handler, conn.server = 767, None, self.server
        conn.tracked_players, conn.tracked_entities, conn.loaded_chunks = set(), set(), {(0, 0), (1, 0)}
        conn.on_ground, conn.alive, conn.fall_start_y, conn.yaw, conn.pitch = True, True, 64.0, -90.0, 0.0
        conn.food, conn.saturation, conn.health, conn.exhaustion, conn.food_tick_timer = 20, 0.0, 20.0, 0.0, 0
        conn.effects, conn.max_health, conn.absorption = EffectContainer(), 20.0, 0.0
        conn.damage_cooldown_ticks, conn.last_damage_reason, conn.fire_ticks = 0, "", 0
        conn.advancement_progress = {}
        for slot, item in dict(items).items():
            conn.inventory_obj.set_slot(slot, item)
        self.players.append(conn)
        return conn

    def mob(self, kind="cow", x=5.5, z=0.5):
        mob = self.manager.create_mob(x, 64.0, z, kind)
        mob.on_ground, mob.ai_enabled = True, False
        return mob

    def arrow(self, x=0.5, y=65.0, z=0.5, v=(3.0, 0.0, 0.0), item="arrow", owner=None, weapon=None, **nbt):
        arrow = arrows.create(self.server, x, y, z, stack(item, **nbt), weapon, owner)
        arrow.vx, arrow.vy, arrow.vz = v
        return arrow

    def ticks(self, n=1):
        for _ in range(n):
            self.manager.tick()
            self.a.run(run_events(self.server))


# ---------------------------------------------------------------- shapes and flight

class Shapes(Base):
    def test_boxes(self):
        s = self.a.S
        self.assertEqual(collision_boxes(s("stone")), ((0, 0, 0, 1, 1, 1),))
        self.assertEqual(collision_boxes(s("short_grass")), ())
        self.assertEqual(collision_boxes(s("oak_slab", type="bottom", waterlogged="false")), ((0, 0, 0, 1, 0.5, 1),))

    def test_rays(self):
        self.put((3, 64, 0), "oak_slab", type="bottom", waterlogged="false")
        get = self.server.get_block_at
        self.assertIsNone(raycast(get, (0.5, 64.75, 0.5), (6.5, 64.75, 0.5)))
        pos, face, point = raycast(get, (0.5, 64.25, 0.5), (6.5, 64.25, 0.5))
        self.assertEqual((pos, face), ((3, 64, 0), "west"))
        self.assertAlmostEqual(point[0], 3.0)
        pos, face, point = raycast(get, (3.5, 66.0, 0.5), (3.5, 62.0, 0.5))
        self.assertEqual((pos, face), ((3, 64, 0), "up"))
        self.assertAlmostEqual(point[1], 64.5)


class Flight(Base):
    def test_moves_like_vanilla(self):
        arrow = self.arrow(y=80.0, v=(1.0, 0.5, 0.0))
        self.ticks()
        self.assertAlmostEqual(arrow.x, 1.5)
        self.assertAlmostEqual(arrow.y, 80.5)
        self.assertAlmostEqual(arrow.vx, 0.99)
        self.assertAlmostEqual(arrow.vy, 0.5 * 0.99 - 0.05)
        self.assertAlmostEqual(arrow.yaw, 90.0)

    def test_sticks_and_falls_when_the_block_goes(self):
        self.put((8, 65, 0), "stone")
        arrow = self.arrow(y=65.5)
        self.ticks(5)
        self.assertTrue(arrow.in_ground)
        self.assertAlmostEqual(arrow.x, 8 - 0.05, places=2)
        self.assertIn("entity.arrow.hit", self.sounds)
        self.put((8, 65, 0), "air")
        self.ticks(40)
        self.assertTrue(arrow.in_ground)
        self.assertAlmostEqual(arrow.y, 64.0, delta=0.1)

    def test_goes_after_a_minute_in_the_ground(self):
        arrow = self.arrow(v=(0.0, -1.0, 0.0))
        self.ticks(1195)
        self.assertTrue(arrow.alive)
        self.ticks(15)
        self.assertFalse(arrow.alive)
        self.assertEqual(self.manager.of_kind("arrow"), [])

    def test_spawn_packet_and_colour(self):
        from handlers.play.entities import _send_generic_entity_spawn
        shooter = self.player()
        self.a.run(_send_generic_entity_spawn(shooter, self.arrow(owner=shooter, y=80.0)))
        spawn = next(p for pid, p in shooter.sent if pid == 0x01)
        self.assertEqual(read_varint(spawn, len(spawn) - 7)[0], shooter.entity_id)
        self.assertEqual(arrows.colour(self.arrow(y=80.0)), -1)
        poison = arrows.colour(self.arrow(y=80.0, item="tipped_arrow", potion="poison"))
        self.assertEqual(poison & 0xFFFFFF, 8889187)
        self.assertEqual([p[-1] for pid, p in shooter.sent if pid == METADATA], [0xFF])


# ---------------------------------------------------------------- hits

class Hits(Base):
    def test_damage_is_speed_times_base(self):
        cow = self.mob()
        self.arrow(v=(1.0, 0.0, 0.0), x=4.0)
        self.ticks(2)
        self.assertEqual(cow.health, 10.0 - 2)
        self.assertEqual((cow.arrow_count, self.manager.of_kind("arrow")), (1, []))

    def test_power_punch_and_flame(self):
        cow = self.mob()
        cow.health = cow.max_health = 40.0
        bow = stack("bow", enchantments={"power": 5, "punch": 2, "flame": 1})
        arrow = self.arrow(v=(2.0, 0.0, 0.0), x=4.0, weapon=bow)
        self.assertGreater(arrow.fire_ticks, 0)
        self.manager.tick()
        self.a.run(run_events(self.server))
        self.assertEqual(cow.health, 40.0 - math.ceil(2.0 * (2.0 + 3.0)))
        self.assertEqual(cow.fire_ticks, 100)
        self.assertAlmostEqual(cow.vx, 0.4 + 1.2)
        self.assertAlmostEqual(cow.vy, 0.4 + 0.1)

    def test_critical_hits_do_more(self):
        seen = set()
        for _ in range(60):
            cow = self.mob()
            cow.health = 100.0
            self.arrow(x=4.0).critical = True
            self.ticks()
            seen.add(100 - cow.health)
            self.manager.remove_entity(cow.entity_id)
        self.assertEqual(seen, set(range(6, 11)))

    def test_bounces_off_what_it_cannot_hurt(self):
        cow = self.mob()
        cow.invulnerable = True
        arrow = self.arrow(x=4.0, v=(1.0, 0.0, 0.0))
        self.ticks()
        self.assertEqual(cow.health, 10.0)
        self.assertTrue(arrow.alive)
        self.assertLess(arrow.vx, 0.0)
        self.assertAlmostEqual(arrow.vx, -0.1 * 0.99)

    def test_endermen_teleport(self):
        for x in range(-4, 30):
            for y in range(64, 68):
                self.put((x, y, 3), "air")
        ender = self.mob("enderman")
        arrow = self.arrow(x=4.0)
        with mock.patch("world.enderman.teleport", return_value=True) as teleport:
            self.ticks()
        teleport.assert_called_once()
        self.assertEqual(ender.health, 40.0)
        self.assertTrue(arrow.alive)
        self.assertGreater(arrow.x, 6.0)

    def test_the_shooter_is_not_hit_at_once(self):
        steve = self.player()
        self.arrow(owner=steve, y=65.5, v=(0.0, 0.0, 0.5))
        self.ticks()
        self.assertEqual(steve.health, 20.0)

    def test_tipped_and_spectral_arrows(self):
        steve = self.player(x=5.5)
        self.arrow(x=4.0, item="tipped_arrow", potion="poison")
        self.ticks()
        self.assertEqual(steve.effects.get("poison").duration, 900 // 8)
        steve.damage_cooldown_ticks = 0
        self.arrow(x=4.0, item="spectral_arrow")
        self.ticks()
        self.assertEqual(steve.effects.get("glowing").duration, 200)
        cow = self.mob(x=8.5)
        cow.health = cow.max_health = 40.0
        self.arrow(x=7.0, v=(1.0, 0.0, 0.0), item="tipped_arrow", potion="harming")
        self.ticks()
        self.assertEqual(cow.health, 34.0)              # 2, then 6 within the same half second

    def test_player_hit(self):
        steve, alex = self.player(), self.player(x=5.5, name="Alex")
        self.server.config["pvp"] = False
        self.arrow(x=2.0, owner=steve)
        self.ticks(2)
        self.assertEqual(alex.health, 20.0)
        self.server.config["pvp"] = True
        self.arrow(x=2.0, owner=steve).left_owner = True
        self.ticks()
        self.assertEqual(alex.health, 14.0)
        self.assertIn((GAME_EVENT, struct.pack(">Bf", 6, 0.0)), steve.sent)
        self.assertIn(VELOCITY, [pid for pid, _ in alex.sent])
        self.assertIn("adventure/shoot_arrow", steve.advancement_progress)

    def test_death_messages(self):
        from handlers.play.join import resolve_damage_source
        steve = self.player()
        for owner, wanted in ((steve, {"text": "Steve"}), (self.mob("stray"), {"translate": "entity.minecraft.stray"}),
                              (None, {"translate": "entity.minecraft.arrow"})):
            kind, message = resolve_damage_source(steve, arrows.death_reason(self.arrow(y=80.0, owner=owner)))
            self.assertEqual((kind, message["translate"], message["with"][1]),
                             ("minecraft:arrow", "death.attack.arrow", wanted))

    def test_sniper_duel_needs_50_blocks_and_an_arrow(self):
        from handlers.play.combat import damage_mob
        steve = self.player()
        for x, damage_type, done in ((20.5, "minecraft:arrow", False), (60.5, "minecraft:player_attack", False),
                                     (60.5, "minecraft:arrow", True)):
            damage_mob(self.server, self.mob("skeleton", x=x), 100.0, source=steve, damage_type=damage_type)
            self.assertEqual("adventure/sniper_duel" in steve.advancement_progress, done)

    def test_a_skeleton_kills_a_creeper_for_a_disc(self):
        for owner, wanted in ((self.mob("skeleton", x=20.5), 1), (self.player(x=20.5), 0)):
            creeper = self.mob("creeper")
            creeper.health = 1.0
            arrow = self.arrow(x=4.0, owner=owner)
            arrow.left_owner = True
            self.ticks()
            found = [i for i in self.manager.of_kind("item") if "music_disc" in i.item_name]
            self.assertEqual(len(found), wanted)
            for item in found:
                self.manager.remove_entity(item.entity_id)


# ---------------------------------------------------------------- blocks

class Blocks(Base):
    def shoot_at(self, pos, z=0.5, y=0.5, **kwargs):
        arrow = self.arrow(x=pos[0] - 2.0, y=pos[1] + y, z=z, **kwargs)
        self.ticks(2)
        return arrow

    def run_engine(self, n):
        for _ in range(n):
            self.server.redstone_engine.tick()

    def test_target(self):
        self.put((8, 65, 0), "target", power="0")
        steve = self.player(x=-3.5)
        self.shoot_at((8, 65, 0), owner=steve)
        self.assertEqual(self.props((8, 65, 0))[1]["power"], "15")
        self.assertNotIn("adventure/bullseye", steve.advancement_progress)      # from 11 blocks
        self.run_engine(19)
        self.assertEqual(self.props((8, 65, 0))[1]["power"], "15")
        self.run_engine(2)
        self.assertEqual(self.props((8, 65, 0))[1]["power"], "0")
        steve.x = -30.0
        self.shoot_at((8, 65, 0), owner=steve)
        self.assertIn("adventure/bullseye", steve.advancement_progress)

    def test_target_strength(self):
        self.assertEqual([arrows.target_strength((0, 0, 0), "west", (0.0, 0.5, 0.5 + off)) for off in
                          (0.0, 0.1, 0.25, 0.49, 0.5)], [15, 12, 8, 1, 1])

    def test_wooden_buttons_stay_pressed(self):
        for name, pressed in (("oak_button", "true"), ("stone_button", "false")):
            self.put((8, 65, 0), "stone")
            self.put((7, 65, 0), name, face="wall", facing="west", powered="false")
            arrow = self.shoot_at((8, 65, 0))
            self.assertTrue(arrow.in_ground)
            self.assertEqual(self.props((7, 65, 0))[1]["powered"], pressed)
            self.run_engine(95)
            self.assertEqual(self.props((7, 65, 0))[1]["powered"], pressed)
            self.manager.remove_entity(arrow.entity_id)
            self.run_engine(35)
            self.assertEqual(self.props((7, 65, 0))[1]["powered"], "false")

    def test_wooden_pressure_plates(self):
        self.put((5, 64, 0), "oak_pressure_plate", powered="false")
        self.put((7, 64, 0), "stone_pressure_plate", powered="false")
        for x in (5, 7):
            self.arrow(x=x + 0.5, y=66.0, v=(0.0, -1.5, 0.0))
        self.ticks(3)
        self.assertEqual(self.props((5, 64, 0))[1]["powered"], "true")
        self.assertEqual(self.props((7, 64, 0))[1]["powered"], "false")

    def test_burning_arrows_light_things(self):
        bow = stack("bow", enchantments={"flame": 1})
        for name, props in (("campfire", {"lit": "false", "waterlogged": "false"}), ("candle_cake", {"lit": "false"})):
            for weapon, lit in ((None, "false"), (bow, "true")):
                self.put((8, 65, 0), name, **props)
                arrow = self.shoot_at((8, 65, 0), y=0.2, weapon=weapon)
                self.assertEqual(self.props((8, 65, 0))[1]["lit"], lit, name)
                self.manager.remove_entity(arrow.entity_id)
        self.put((8, 65, 0), "tnt")
        self.shoot_at((8, 65, 0))
        self.assertEqual(self.props((8, 65, 0))[0], "tnt")
        self.shoot_at((8, 65, 0), weapon=bow)
        self.assertEqual(self.props((8, 65, 0))[0], "air")
        self.assertEqual(len(self.manager.of_kind("tnt")), 1)

    def test_bell_and_chorus_flower(self):
        self.put((8, 65, 0), "bell", attachment="floor", facing="east", powered="false")
        self.shoot_at((8, 65, 0), y=0.4)
        self.assertIn("block.bell.use", self.sounds)
        self.put((8, 65, 0), "chorus_flower", age="0")
        self.shoot_at((8, 65, 0))
        self.assertEqual(self.props((8, 65, 0))[0], "air")
        self.assertEqual([i.item_name for i in self.manager.of_kind("item")], ["minecraft:chorus_flower"])

    def test_dispenser_shoots(self):
        from world.block_behavior import container_manager
        for block, kind in (("dispenser", "arrow"), ("dropper", "item")):
            self.put((3, 65, 0), block, facing="east", triggered="false")
            box = container_manager.create_container(3, 65, 0, block)
            box.items[0] = stack("tipped_arrow", 2, potion="poison")
            self.server.redstone_engine._dispense({"pos": (3, 65, 0), "facing": "east", "block": "minecraft:" + block})
            entity = self.manager.of_kind(kind)[0]
            self.assertEqual(box.items[0].count, 1)
            if kind == "arrow":
                self.assertAlmostEqual(math.hypot(entity.vx, entity.vy, entity.vz), 1.1, delta=0.4)
                self.assertEqual((entity.potion, entity.pickup, entity.spawn_data), ("poison", arrows.ALLOWED, 0))
            else:
                self.assertEqual(entity.item_stack().nbt, {"potion": "poison"})


class NativeBlocks(Blocks):
    native = True


# ---------------------------------------------------------------- players

class Bow(Base):
    def use(self, conn):
        from handlers.play.effects import handle_use_item
        return self.a.run(handle_use_item(conn, write_varint(0) + write_varint(1) + struct.pack(">ff", conn.yaw, conn.pitch),
                                          self.server))

    def draw(self, conn, ticks):
        self.assertTrue(self.use(conn))
        for _ in range(ticks):
            self.a.run(item_use.tick(conn, self.server))

    def release(self, conn):
        from handlers.play.blocks import _handle_block_dig
        self.a.run(_handle_block_dig(conn, write_varint(5) + write_position(0, 0, 0) + b"\0" + write_varint(0),
                                     self.server))
        return self.manager.of_kind("arrow")

    def test_full_draw(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5)})
        self.draw(conn, 20)
        self.assertEqual(item_use.living_flags(conn), 1)
        arrow, = self.release(conn)
        self.assertAlmostEqual(math.hypot(arrow.vx, arrow.vy, arrow.vz), 3.0, delta=0.15)
        self.assertGreater(arrow.vx, 2.8)
        self.assertAlmostEqual(arrow.y, 64.0 + 1.52)
        self.assertEqual((arrow.critical, arrow.pickup), (True, arrows.ALLOWED))
        self.assertEqual(conn.inventory_obj.get_slot(9).count, 4)
        self.assertEqual(conn.inventory_obj.get_slot(0).damage, 1)
        self.assertIn("entity.arrow.shoot", self.sounds)
        self.assertIsNone(conn.using)

    def test_half_draw_and_a_tap(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5)})
        self.draw(conn, 2)
        self.assertEqual(self.release(conn), [])
        self.draw(conn, 10)
        arrow, = self.release(conn)
        self.assertAlmostEqual(math.hypot(arrow.vx, arrow.vy, arrow.vz), 3.0 * 1.25 / 3.0, delta=0.1)
        self.assertFalse(arrow.critical)

    def test_needs_an_arrow(self):
        conn = self.player(items={0: stack("bow")})
        self.assertFalse(self.use(conn))
        creative = self.player(items={0: stack("bow")}, gamemode="creative")
        self.draw(creative, 20)
        arrow, = self.release(creative)
        self.assertEqual(arrow.pickup, arrows.CREATIVE_ONLY)
        self.assertEqual(creative.inventory_obj.get_slot(0).damage, 0)

    def test_infinity_only_for_plain_arrows(self):
        for item, left, pickup in (("arrow", 5, arrows.CREATIVE_ONLY), ("tipped_arrow", 4, arrows.ALLOWED)):
            conn = self.player(items={0: stack("bow", enchantments={"infinity": 1}), 9: stack(item, 5)})
            self.draw(conn, 20)
            arrow = self.release(conn)[-1]
            self.assertEqual((conn.inventory_obj.get_slot(9).count, arrow.pickup), (left, pickup))

    def test_off_hand_arrows_first(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5), 40: stack("spectral_arrow", 1)})
        self.draw(conn, 20)
        arrow, = self.release(conn)
        self.assertEqual(arrow.variant, "spectral_arrow")
        self.assertIsNone(conn.inventory_obj.get_slot(40))

    def test_changing_the_slot_does_not_shoot(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5)})
        self.draw(conn, 20)
        conn.selected_hotbar_slot = 1
        self.a.run(item_use.tick(conn, self.server))
        self.assertEqual(self.release(conn), [])

    def test_a_worn_out_bow_breaks(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5)})
        conn.inventory_obj.get_slot(0).damage = 383
        self.draw(conn, 20)
        self.assertEqual(len(self.release(conn)), 1)
        self.assertIsNone(conn.inventory_obj.get_slot(0))

    def test_the_movement_of_the_player_counts(self):
        conn = self.player(items={0: stack("bow"), 9: stack("arrow", 5)})
        self.draw(conn, 19)
        conn.z += 0.25
        self.a.run(item_use.tick(conn, self.server))
        arrow, = self.release(conn)
        self.assertAlmostEqual(arrow.vz, 0.25, delta=0.12)

    def test_who_can_pick_it_up(self):
        steve, creative = self.player(), self.player(gamemode="creative")
        arrow = self.arrow(owner=steve, v=(0.0, -1.0, 0.0))
        self.assertFalse(arrow.can_pick_up(steve))
        self.ticks(12)
        self.assertTrue(arrow.can_pick_up(steve))
        arrow.pickup = arrows.CREATIVE_ONLY
        self.assertEqual((arrow.can_pick_up(steve), arrow.can_pick_up(creative)), (False, True))
        arrow.pickup = arrows.DISALLOWED
        self.assertFalse(arrow.can_pick_up(creative))

    def test_nbt(self):
        steve = self.player()
        steve.uuid = "0f0e0d0c-0b0a-0908-0706-050403020100"
        tag = save(self.arrow(owner=steve, item="tipped_arrow", potion="poison", weapon=stack("bow")))
        self.assertEqual((tag["item"]["id"], tag["item"]["count"]), ("minecraft:tipped_arrow", 1))
        self.assertIn("poison", str(tag["item"]["components"]["minecraft:potion_contents"]))
        self.assertIn("Owner:[I;252579084,", to_snbt(tag))
        self.assertEqual(tag["weapon"], {"id": "minecraft:bow", "count": 1})


# ---------------------------------------------------------------- mobs

class Skeletons(Base):
    def skeleton(self, kind="skeleton", x=8.5):
        mob = self.mob(kind, x=x)
        mob.ai_enabled = True
        eq.set_item(mob, eq.MAIN, stack("bow"))
        return mob

    def shots(self, ticks):
        times = []
        for tick in range(ticks):
            self.ticks()
            for arrow in self.manager.of_kind("arrow"):
                times.append(tick)
                self.manager.remove_entity(arrow.entity_id)
        return times

    def test_shoots_every_three_seconds(self):
        for difficulty, kind, wanted in (("normal", "skeleton", 60), ("hard", "skeleton", 40), ("normal", "bogged", 90)):
            self.players.clear()
            self.player()
            self.server.config["difficulty"] = difficulty
            mob = self.skeleton(kind)
            times = self.shots(300)
            gaps = {b - a for a, b in zip(times, times[1:])}
            self.assertEqual(gaps, {wanted}, (difficulty, kind, times))
            self.manager.remove_entity(mob.entity_id)

    def test_the_arrow_hits_and_carries_the_effect(self):
        steve = self.player()
        steve.health = 1000.0
        self.skeleton("stray")
        self.server.config["difficulty"] = "hard"
        self.ticks(200)
        self.assertLess(steve.health, 1000.0)
        self.assertGreater(steve.effects.get("slowness").duration, 400)
        self.assertEqual(steve.last_damage_reason, "stray的箭")

    def test_no_shot_through_a_wall(self):
        self.player()
        mob = self.skeleton()
        for z in range(-16, 17):
            for y in (64, 65, 66):
                self.put((5, y, z), "stone")
        self.assertEqual(self.shots(100), [])
        self.assertFalse(mob.aiming)
        for z in range(-16, 17):
            for y in (64, 65, 66):
                self.put((5, y, z), "air")
        self.assertNotEqual(self.shots(100), [])

    def test_without_a_bow_it_walks_up(self):
        self.player()
        mob = self.skeleton()
        eq.set_item(mob, eq.MAIN, None)
        self.assertEqual(self.shots(100), [])
        self.assertLess(mob.x, 5.0)

    def test_drawing_is_visible(self):
        from handlers.play.entities import build_mob_data
        self.player()
        mob = self.skeleton()
        calm = build_mob_data(mob)
        for _ in range(60):
            self.ticks()
            if mob.draw_ticks is not None:
                break
        data = build_mob_data(mob)
        self.assertIn(bytes((8, 0, 1)), data)
        self.assertIn(bytes((15, 0, 4)), data)
        self.assertIn(bytes((15, 0, 0)), calm)


class Equipment(Base):
    def test_every_skeleton_gets_a_bow(self):
        from world.spawning import finalize_spawn
        for kind, held in (("skeleton", "bow"), ("stray", "bow"), ("bogged", "bow"), ("cow", None)):
            mob = MobEntity(1, 0.0, 64.0, 0.0, kind)
            finalize_spawn(mob, random.Random(3), server=self.server)
            item = eq.item(mob, eq.MAIN)
            self.assertEqual(item and item.item_id, held and "minecraft:" + held)

    def spawn(self, kind="zombie", n=4000, **world):
        self.server.config["difficulty"] = world.get("difficulty", "hard")
        self.server.world_time = world.get("time", 72000 + 1440000 + 18000)
        rng = random.Random(1)
        out = []
        for _ in range(n):
            mob = MobEntity(1, 0.0, 64.0, 0.0, kind)
            eq.finalize_spawn(mob, rng, self.server, datetime.date(2026, world.get("month", 7), 31))
            out.append(mob)
        return out

    def test_armor_depends_on_the_difficulty(self):
        new = self.spawn(difficulty="normal", time=18000)
        self.assertFalse(any(any(mob.equipment[eq.FEET:]) for mob in new))
        old = self.spawn()
        multiplier = monsters.special_multiplier(self.server)
        self.assertGreater(multiplier, 0.4)
        share = sum(mob.equipment[eq.FEET] is not None for mob in old) / len(old)
        self.assertAlmostEqual(share, 0.15 * multiplier, delta=0.02)
        for mob in old:                                 # from the feet up without a gap, one material
            worn = [item is not None for item in mob.equipment[eq.FEET:]]
            self.assertEqual(worn, sorted(worn, reverse=True))
            self.assertLessEqual(len({i.item_id.split("_")[0] for i in mob.equipment[eq.FEET:] if i}), 1)
        self.assertTrue(any(i.nbt.get("enchantments") for mob in old for i in mob.equipment if i))
        tools = [mob.equipment[eq.MAIN].item_id for mob in old if mob.equipment[eq.MAIN]]
        self.assertAlmostEqual(len(tools) / len(old), 0.05, delta=0.015)
        self.assertEqual(set(tools), {"minecraft:iron_sword", "minecraft:iron_shovel"})

    def test_halloween(self):
        heads = [mob.equipment[eq.HEAD].item_id for mob in self.spawn(difficulty="normal", time=0, month=10)
                 if mob.equipment[eq.HEAD]]
        self.assertAlmostEqual(len(heads) / 4000, 0.25, delta=0.03)
        self.assertEqual(set(heads), {"minecraft:carved_pumpkin", "minecraft:jack_o_lantern"})

    def test_armor_protects(self):
        from handlers.play.combat import damage_mob
        for armor, wanted in ((False, 20 - 10 * (1 - max(2 - 10 / 2.0, 0.4) / 25)), (True, None)):
            zombie = self.mob("zombie")
            if armor:
                for slot, piece in eq._PIECES.items():
                    eq.set_item(zombie, slot, stack("diamond_" + piece))
                wanted = 20 - 10 * (1 - max(22 - 10 / (2 + 8 / 4), 22 * 0.2) / 25)
            damage_mob(self.server, zombie, 10.0, damage_type="minecraft:player_attack")
            self.assertAlmostEqual(zombie.health, wanted, places=4)
        burnt = self.mob("zombie")
        damage_mob(self.server, burnt, 1.0, damage_type="minecraft:on_fire")
        self.assertEqual(burnt.health, 19.0)

    def test_weapons_hurt_more(self):
        zombie = self.mob("zombie")
        self.assertEqual(eq.weapon_damage(zombie), 0.0)
        eq.set_item(zombie, eq.MAIN, stack("iron_sword", enchantments={"sharpness": 1}))
        self.assertEqual(eq.weapon_damage(zombie), 6.0)

    def test_drops(self):
        from handlers.play.combat import damage_mob
        steve = self.player(x=20.5)

        def dropped(killer, chance, n=150):
            for item in self.manager.of_kind("item"):
                self.manager.remove_entity(item.entity_id)
            for _ in range(n):
                zombie = self.mob("zombie")
                eq.set_item(zombie, eq.HEAD, stack("iron_helmet"))
                zombie.drop_chances[eq.HEAD] = chance
                damage_mob(self.server, zombie, 1000.0, source=killer)
            return [i.item_stack() for i in self.manager.of_kind("item") if i.item_name == "minecraft:iron_helmet"]
        self.assertEqual(dropped(None, 1.0), [])
        self.assertEqual(dropped(steve, 0.0), [])
        worn = dropped(steve, 1.0)
        self.assertEqual(len(worn), 150)
        self.assertGreater(len({i.damage for i in worn}), 20)
        self.assertEqual({i.damage for i in dropped(None, 2.0)}, {0})
        self.assertTrue(0 < len(dropped(steve, 0.085, 400)) < 80)

    def test_a_helmet_burns_instead(self):
        zombie = self.mob("zombie")
        eq.set_item(zombie, eq.HEAD, stack("leather_helmet"))
        with mock.patch("world.monsters.in_sunlight", return_value=True), \
                mock.patch("world.monsters.is_wet", return_value=False):
            for _ in range(40):
                monsters.tick(zombie, self.server)
            self.assertLessEqual(zombie.fire_ticks, 0)
            self.assertGreater(zombie.equipment[eq.HEAD].damage, 5)
            for _ in range(200):
                monsters.tick(zombie, self.server)
        self.assertIsNone(zombie.equipment[eq.HEAD])
        self.assertGreater(zombie.fire_ticks, 0)
        self.assertIn(("status", zombie, 49), self.manager.mob_events)

    def test_nbt(self):
        text = ('{HandItems:[{id:"minecraft:iron_sword",count:1,components:{"minecraft:enchantments":'
                '{levels:{"minecraft:sharpness":2}},"minecraft:custom_name":\'"Hi"\'}},{}],'
                'ArmorItems:[{},{},{},{id:"minecraft:iron_helmet",count:1,components:{"minecraft:damage":7}}],'
                'ArmorDropChances:[0.085f,0.085f,0.085f,2.0f]}')
        mob = MobEntity(1, 0.0, 64.0, 0.0, "zombie")
        load_mob(mob, parse_compound(text))
        self.assertEqual(mob.equipment[eq.MAIN].nbt, {"enchantments": {"sharpness": 2}})
        self.assertEqual((mob.equipment[eq.HEAD].damage, mob.drop_chances[eq.HEAD]), (7, 2.0))
        tag = save(mob)
        again = MobEntity(2, 0.0, 64.0, 0.0, "zombie")
        load_mob(again, tag)
        self.assertEqual(to_snbt(save(again)["HandItems"]), to_snbt(tag["HandItems"]))
        self.assertIn("minecraft:custom_name", to_snbt(tag["HandItems"]))
        self.assertEqual(to_snbt(tag["ArmorItems"][3]),
                         '{components:{"minecraft:damage":7},count:1,id:"minecraft:iron_helmet"}')

    def test_clients_see_it(self):
        steve = self.player()
        zombie = self.mob("zombie")
        steve.tracked_entities.add(zombie.entity_id)
        self.a.run(eq.sync(self.server))
        self.assertEqual(steve.sent, [])
        eq.set_item(zombie, eq.CHEST, stack("iron_chestplate"))
        self.a.run(eq.sync(self.server))
        self.a.run(eq.sync(self.server))
        self.assertEqual(len(steve.sent), 1)
        self.assertEqual(steve.sent[0][1], eq.payload(zombie))

    def test_old_skeletons_keep_shooting(self):
        from world.entity_storage import _give_bow
        tag = {"id": "minecraft:stray", "HandItems": [{}, {}]}
        _give_bow(tag)
        self.assertEqual(tag["HandItems"][0]["id"], "minecraft:bow")
        tag = {"id": "minecraft:zombie", "HandItems": [{}, {}]}
        _give_bow(tag)
        self.assertEqual(tag["HandItems"], [{}, {}])


if __name__ == "__main__":
    unittest.main()
