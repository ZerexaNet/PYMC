"""Sculk sensors: block phases on both engines and the vibration system (world/vibrations.py).

Expected values are worked out by hand from the 1.21.1 classes SculkSensorBlock,
CalibratedSculkSensorBlockEntity, VibrationSystem and VibrationSelector."""

import asyncio
import json
import os
import struct
import tempfile
import unittest
from types import SimpleNamespace

from rs_harness import S, World
from world import vibrations
from world.vibrations import post_at_block

LOADED = {(cx, cz) for cx in range(-3, 4) for cz in range(-3, 4)}
SENSOR = (0, 64, 0)


class _Case(unittest.TestCase):
    native = False

    def setUp(self):
        self.w = World(native=self.native)
        self.server = self.w.server
        self.server._time_manager = SimpleNamespace(age=100)
        self.loaded = SimpleNamespace(x=0.0, y=64.0, z=0.0, gamemode="survival", loaded_chunks=set(LOADED),
                                      protocol_version=0)
        self.server.get_online_players = lambda: [self.loaded]

    def tick(self, n=1):
        """One game tick in server order: block ticks, then block entities."""
        for _ in range(n):
            self.server._time_manager.age += 1
            self.w.tick()
            vibrations.tick_sensors(self.server)

    def phase(self, pos=SENSOR):
        return self.w.props(*pos)["sculk_sensor_phase"]

    def ticks_until_active(self, pos=SENSOR, limit=40):
        for n in range(1, limit):
            self.tick()
            if self.phase(pos) == "active":
                return n
        return None


class SculkSensorTest(_Case):
    def test_phases_and_signal(self):
        w = self.w
        w.set(*SENSOR, S("sculk_sensor"))
        w.set(1, 64, 0, S("comparator", facing="west"))
        w.set(0, 64, 1, S("redstone_wire"))
        self.assertTrue(w.engine.on_sculk_activate(*SENSOR, 9, 5))
        self.assertFalse(w.engine.on_sculk_activate(*SENSOR, 3, 2))     # not inactive
        self.assertEqual(w.props(0, 64, 1)["power"], "9")
        self.assertEqual(w.engine.signal_at(*SENSOR, "up"), 9)
        phases = []
        for _ in range(45):
            w.tick()
            phases.append(self.phase())
        self.assertEqual((phases.index("cooldown"), phases.index("inactive")), (29, 39))
        self.assertEqual(w.props(0, 64, 1)["power"], "0")

    def test_comparator_reads_the_frequency_while_active(self):
        w = self.w
        w.set(*SENSOR, S("sculk_sensor"))
        w.set(1, 64, 0, S("comparator", facing="west"))
        w.engine.on_sculk_activate(*SENSOR, 9, 5)
        w.tick(3)
        self.assertEqual(w.engine.comparator_outputs()[(1, 64, 0)], 5)
        w.tick(32)
        self.assertFalse(w.engine.comparator_outputs().get((1, 64, 0)))

    def test_calibrated_is_active_10_ticks_and_dead_at_its_facing(self):
        w = self.w
        w.set(*SENSOR, S("calibrated_sculk_sensor", facing="north"))
        w.engine.on_sculk_activate(*SENSOR, 9, 5)
        self.assertEqual([w.engine.signal_at(*SENSOR, d) for d in ("north", "south", "up")], [0, 9, 9])
        w.tick(9)
        self.assertEqual(self.phase(), "active")
        w.tick()
        self.assertEqual(self.phase(), "cooldown")

    def test_removing_an_active_sensor_updates_the_wire(self):
        w = self.w
        w.set(*SENSOR, S("sculk_sensor"))
        w.set(0, 64, 1, S("redstone_wire"))
        w.engine.on_sculk_activate(*SENSOR, 9, 5)
        w.set(*SENSOR, 0)
        self.assertEqual(w.props(0, 64, 1)["power"], "0")

    def test_frequency_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            self.w.storage.world_dir = folder
            self.w.set(*SENSOR, S("sculk_sensor"))
            self.w.engine.on_sculk_activate(*SENSOR, 9, 5)
            self.w.engine.save()
            with open(os.path.join(folder, self.w.engine.TICKS_FILE), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["sculk"], [[list(SENSOR), 5]])
            again = type(self.w.engine)(self.server)
            again.save()
            with open(os.path.join(folder, again.TICKS_FILE), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["sculk"], [[list(SENSOR), 5]])


class VibrationTest(_Case):
    def test_travels_one_block_per_tick_and_weakens(self):
        # 15 - floor(15 / 8 * distance), after max(1, distance) ticks
        for distance, ticks, power in ((1, 1, "14"), (2, 2, "12"), (5, 5, "6"), (8, 8, "1")):
            with self.subTest(distance=distance):
                self.setUp()
                self.w.set(*SENSOR, S("sculk_sensor"))
                post_at_block(self.server, "block_change", (distance, 64, 0))
                self.assertEqual(self.ticks_until_active(), ticks)
                self.assertEqual(self.w.props(*SENSOR)["power"], power)

    def test_range(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        post_at_block(self.server, "block_change", (9, 64, 0))
        self.assertIsNone(self.ticks_until_active())
        self.w.set(*SENSOR, S("calibrated_sculk_sensor"))
        post_at_block(self.server, "block_change", (16, 64, 0))
        self.assertEqual(self.ticks_until_active(), 16)

    def test_nearest_then_highest_frequency_wins(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        post_at_block(self.server, "explode", (4, 64, 0))
        post_at_block(self.server, "eat", (2, 64, 0))
        post_at_block(self.server, "block_open", (0, 64, 2))
        post_at_block(self.server, "eat", (0, 64, -2))
        candidate = self.server._vibrations.data[SENSOR].candidate
        self.assertEqual((candidate.event, candidate.distance), ("block_open", 2.0))

    def test_deaf_while_travelling_active_and_cooling_down(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        post_at_block(self.server, "block_change", (5, 64, 0))
        self.tick()
        post_at_block(self.server, "explode", (1, 64, 0))
        self.assertIsNone(self.server._vibrations.data[SENSOR].candidate)
        self.tick(4)
        self.assertEqual(self.phase(), "active")
        for phase, ticks in (("active", 30), ("cooldown", 10)):
            self.assertEqual(self.phase(), phase)
            post_at_block(self.server, "explode", (1, 64, 0))
            self.assertNotIn(SENSOR, self.server._vibrations.data)
            self.tick(ticks)
        self.assertEqual(self.phase(), "inactive")
        post_at_block(self.server, "explode", (1, 64, 0))
        self.assertEqual(self.ticks_until_active(), 1)

    def test_wool_blocks_the_line(self):
        for wall, heard in (([(2, 64, 0)], False), ([(2, 65, 0)], True)):
            with self.subTest(wall=wall):
                self.setUp()
                self.w.set(*SENSOR, S("sculk_sensor"))
                for pos in wall:
                    self.w.set(*pos, S("red_wool"))
                post_at_block(self.server, "block_change", (4, 64, 0))
                self.assertEqual(self.ticks_until_active() is not None, heard)

    def test_wool_and_carpets_are_silent(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        for name, heard in (("white_wool", False), ("black_carpet", False), ("moss_carpet", True), ("stone", True)):
            self.server.__dict__.pop("_vibrations", None)
            post_at_block(self.server, "block_place", (3, 64, 0), state=S(name))
            self.assertEqual(SENSOR in vibrations._state_of(self.server).data, heard, name)

    def test_who_caused_it(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        sneaking = SimpleNamespace(sneaking=True, gamemode="survival")
        spectator = SimpleNamespace(sneaking=False, gamemode="spectator")
        for event, entity, heard in (("step", sneaking, False), ("hit_ground", sneaking, False),
                                     ("block_place", sneaking, True), ("block_open", spectator, False),
                                     ("item_interact_start", None, False), ("jukebox_play", None, False)):
            self.server.__dict__.pop("_vibrations", None)
            post_at_block(self.server, event, (3, 64, 0), entity)
            self.assertEqual(SENSOR in vibrations._state_of(self.server).data, heard, event)

    def test_ignores_its_own_placement(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        post_at_block(self.server, "block_place", SENSOR)
        self.assertIsNone(self.ticks_until_active())
        post_at_block(self.server, "block_change", SENSOR)
        self.assertEqual(self.ticks_until_active(), 1)

    def test_calibrated_filters_by_the_signal_behind(self):
        w = self.w
        w.set(*SENSOR, S("calibrated_sculk_sensor", facing="north"))        # the back is south
        w.set(0, 64, 1, S("redstone_wire", power="0"))
        for power in (12, 0):
            w.poke(0, 64, 1, S("redstone_wire", power=str(power), north="side", south="side"))
            heard = []
            for event in ("block_change", "block_destroy"):                 # 11, 12
                self.server.__dict__.pop("_vibrations", None)
                post_at_block(self.server, event, (0, 64, -3))
                heard.append(SENSOR in vibrations._state_of(self.server).data)
            self.assertEqual(heard, [False, True] if power else [True, True])

    def test_waits_for_the_chunks_around(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        self.loaded.loaded_chunks.discard((1, 1))
        post_at_block(self.server, "block_change", (2, 64, 0))
        self.assertIsNone(self.ticks_until_active())
        self.loaded.loaded_chunks.add((1, 1))
        self.assertEqual(self.ticks_until_active(), 1)

    def test_amethyst_passes_the_frequency_on(self):
        far = (6, 64, 0)
        self.w.set(*SENSOR, S("sculk_sensor"))
        self.w.set(1, 64, 0, S("amethyst_block"))
        self.w.set(*far, S("sculk_sensor"))
        post_at_block(self.server, "block_open", (-4, 64, 0))               # 10 blocks from far
        self.assertEqual(self.ticks_until_active(), 4)
        data = self.server._vibrations.data[far]
        self.assertEqual((data.candidate.event, data.candidate.distance), ("resonate_10", 5.0))
        self.assertEqual(self.server._vibrations.sounds,
                         [((1, 64, 0), "minecraft:block.amethyst_block.resonate", 2.0 ** (3 / 12))])
        self.assertEqual(self.ticks_until_active(far), 5)

    def test_redstone_components_are_heard(self):
        w = self.w
        w.set(*SENSOR, S("sculk_sensor"))
        w.set(3, 64, 0, S("lever", face="floor"))
        w.use(3, 64, 0)
        self.assertEqual(self.server._vibrations.data[SENSOR].candidate.event, "block_activate")


class GameEventTest(_Case):
    """The game events of the redstone engine, as (pos, event)."""

    def setUp(self):
        super().setUp()
        self.events = []
        original = vibrations.post_block_events
        vibrations.post_block_events = lambda server, events, actor=None: self.events.extend(
            (pos, event) for pos, event, _ in events)
        self.addCleanup(setattr, vibrations, "post_block_events", original)

    def take(self):
        events, self.events = self.events, []
        return events

    def test_lever_piston_and_destroyed_block(self):
        w = self.w
        w.set(1, 64, 0, S("piston", facing="east"))
        w.set(2, 64, 0, S("dandelion"))
        w.set(0, 64, 0, S("lever", face="floor"))
        self.take()
        w.use(0, 64, 0)
        w.tick(4)
        self.assertEqual(self.take(), [((0, 64, 0), "block_activate"), ((2, 64, 0), "block_destroy"),
                                       ((1, 64, 0), "block_activate")])
        w.use(0, 64, 0)
        w.tick(4)
        self.assertEqual(self.take(), [((0, 64, 0), "block_deactivate"), ((1, 64, 0), "block_deactivate")])

    def test_button_and_doors(self):
        w = self.w
        w.set(1, 64, 0, S("oak_trapdoor"))
        w.set(-1, 64, 0, S("oak_fence_gate"))
        w.set(0, 64, 0, S("stone_button", face="floor"))
        self.take()
        w.use(0, 64, 0)
        events = self.take()
        self.assertEqual(events[-1], ((0, 64, 0), "block_activate"))
        self.assertEqual(set(events[:-1]), {((1, 64, 0), "block_open"), ((-1, 64, 0), "block_open")})
        w.tick(20)
        self.assertEqual({e for _, e in self.take()}, {"block_close", "block_deactivate"})

    def test_note_block_tnt_and_support_loss(self):
        w = self.w
        w.set(1, 64, 0, S("note_block"))
        w.set(-1, 64, 0, S("tnt"))
        w.set(0, 64, 0, S("lever", face="floor"))
        w.set(5, 64, 0, S("redstone_torch"))
        w.set(7, 64, 0, S("rail"))
        self.take()
        w.use(0, 64, 0)
        self.assertEqual({e for e in self.take()}, {((1, 64, 0), "note_block_play"), ((-1, 64, 0), "prime_fuse"),
                                                    ((0, 64, 0), "block_activate")})
        w.set(7, 63, 0, 0)          # BaseRailBlock.neighborChanged drops and removes it without an event
        self.assertEqual((w.name(7, 64, 0), self.take()), ("air", []))
        w.set(5, 63, 0, 0)
        self.assertEqual(self.take(), [((5, 64, 0), "block_destroy")])


class NativeSculkSensorTest(SculkSensorTest):
    native = True


class NativeVibrationTest(VibrationTest):
    native = True


class NativeGameEventTest(GameEventTest):
    native = True


class MovementTest(_Case):
    def setUp(self):
        super().setUp()
        self.events = []
        original = vibrations.post
        vibrations.post = lambda server, event, point, entity=None, state=None: self.events.append((event, state))
        self.addCleanup(setattr, vibrations, "post", original)
        self.p = SimpleNamespace(x=0.5, y=64.0, z=0.5, on_ground=True, gamemode="survival", sneaking=False)
        vibrations.player_moved(self.server, self.p)

    def walk(self, blocks, step=0.25, **attrs):
        self.p.__dict__.update(attrs)
        for _ in range(int(blocks / step)):
            self.p.x += step
            vibrations.player_moved(self.server, self.p)
        events, self.events = self.events, []
        return events

    def test_steps(self):
        # moveDist = 0.6 per block, a step each time it passes a whole number: 9.5 * 0.6 = 5.7
        self.assertEqual(self.walk(9.5), [("step", S("stone"))] * 5)
        self.assertEqual(self.walk(10, sneaking=True), [])
        self.assertEqual(self.walk(10, sneaking=False, flying=True), [])

    def test_step_on_a_carpet_reports_the_carpet(self):
        for x in range(0, 6):
            self.w.set(x, 64, 0, S("red_carpet"))
        self.assertEqual({state for _, state in self.walk(4, y=64.0625)}, {S("red_carpet")})

    def test_landing(self):
        def move(y, on_ground):
            self.p.y, self.p.on_ground = y, on_ground
            vibrations.player_moved(self.server, self.p)
        move(65.0, False)
        move(64.3, False)
        self.assertEqual(self.events, [])
        move(64.0, True)
        self.assertEqual(self.events, [("hit_ground", S("stone"))])
        move(63.5, True)            # a step down while on the ground is no fall
        self.assertEqual(len(self.events), 1)

    def test_swimming(self):
        for x in range(0, 12):
            self.w.set(x, 63, 0, S("water"))
            self.w.set(x, 64, 0, S("water"))
        events = [e for e, _ in self.walk(6, on_ground=False)]
        self.assertEqual((events[0], set(events[1:])), ("splash", {"swim"}))      # splash once, on entering

    def test_walking_on_a_sensor_even_when_sneaking(self):
        self.w.set(0, 64, 0, S("sculk_sensor"))
        self.p.__dict__.update(y=64.5, sneaking=True, x=0.6)
        vibrations.player_moved(self.server, self.p)
        self.assertEqual(self.server._vibrations.data[SENSOR].candidate.event, "step")
        self.tick()
        self.assertEqual((self.phase(), self.w.props(*SENSOR)["power"]), ("active", "15"))


class HandlerTest(_Case):
    def setUp(self):
        super().setUp()
        self.events = []
        original = vibrations.post
        vibrations.post = lambda server, event, point, entity=None, state=None: self.events.append((event, point))
        self.addCleanup(setattr, vibrations, "post", original)

    def test_barrel_opens_once_for_two_players(self):
        from world.block_behavior import BLOCK_BEHAVIORS, close_block_menu, container_manager
        self.w.set(2, 64, 2, S("barrel"))
        self.server.view_distance = 0
        self.events.clear()
        self.addCleanup(container_manager.remove_container, 2, 64, 2)

        async def ignore(*_):
            pass

        def player(i):
            return SimpleNamespace(entity_id=i, gamemode="survival", send_packet=ignore, protocol_version=767,
                                   inventory_obj=None)
        a, b = player(1), player(2)
        behavior = BLOCK_BEHAVIORS["minecraft:barrel"]
        for conn in (a, b):
            asyncio.run(behavior.on_use(conn, self.server, 2, 64, 2, 1, 0))
        self.assertEqual(self.events, [("container_open", (2.5, 64.5, 2.5))])
        for conn in (a, b):
            asyncio.run(close_block_menu(conn, self.server))
        self.assertEqual([e for e, _ in self.events], ["container_open", "container_close"])

    def test_mob_damage_and_death(self):
        from handlers.play.combat import damage_mob
        mob = SimpleNamespace(kind="mob", x=1.0, y=64.0, z=2.0, health=5.0, metadata={}, mob_type="none",
                              profile={}, entity_id=7)
        self.server.entity_manager.remove_entity = lambda _: None
        damage_mob(self.server, mob, 1.0)
        mob.invulnerable_ticks = 0
        damage_mob(self.server, mob, 10.0)
        self.assertEqual([e for e, _ in self.events], ["entity_damage", "entity_damage", "entity_die"])


class TickTest(_Case):
    def test_sends_particle_block_changes_and_resonance(self):
        sent = []

        async def flush():
            sent.append("flush")

        async def play_sound(pos, sound, volume, pitch):
            sent.append((pos, sound))

        async def send_packet(pid, payload):
            sent.append((pid, payload))
        self.server.flush_redstone_output, self.server.play_sound = flush, play_sound
        self.loaded.protocol_version, self.loaded.send_packet = 767, send_packet
        self.w.set(*SENSOR, S("sculk_sensor"))
        self.w.set(0, 64, 1, S("amethyst_block"))
        post_at_block(self.server, "block_change", (2, 64, 0))
        for _ in range(2):
            self.server._time_manager.age += 1
            asyncio.run(vibrations.tick(self.server))
        self.assertEqual(sent, [(0x29, vibrations.particle_payload((2.5, 64.5, 0.5), SENSOR, 2)), "flush",
                                ((0, 64, 1), "minecraft:block.amethyst_block.resonate")])


class ParticleTest(unittest.TestCase):
    def test_payload(self):
        from protocol.data_types import write_position
        payload = vibrations.particle_payload((1.5, 64.0, -2.5), (3, 64, 0), 4)
        self.assertEqual(payload, b"\x00" + struct.pack(">ddd", 1.5, 64.0, -2.5) + struct.pack(">ffff", 0, 0, 0, 0)
                         + struct.pack(">i", 1) + b"\x2d\x00" + write_position(3, 64, 0) + b"\x04")


if __name__ == "__main__":
    unittest.main()
