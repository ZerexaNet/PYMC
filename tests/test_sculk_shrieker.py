"""Sculk shriekers, warning levels, and the game events that players, entities and blocks send.

Expected values are worked out by hand from the 1.21.1 classes SculkShriekerBlock,
SculkShriekerBlockEntity, WardenSpawnTracker, Warden, Entity and the blocks named in each test."""

import asyncio
import unittest
from types import SimpleNamespace

from rs_harness import S, World
from test_sculk_sensor import SENSOR, _Case
from world import sculk_shrieker, vibrations
from world.sculk_shrieker import WardenSpawnTracker, tracker_of
from world.vibrations import post_at_block

SHRIEKER = (4, 64, 0)


class ShriekerTest(_Case):
    def setUp(self):
        super().setUp()
        self.server.config, self.server.gamerules = {"difficulty": "easy"}, {}
        self.w.set(*SHRIEKER, S("sculk_shrieker", can_summon="true"))
        self.sounds = []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append((sound, volume, pitch, category))
        self.server.play_sound = play_sound

    def tick(self, n=1):
        super().tick(n)
        for _ in range(n):
            sculk_shrieker.tick_trackers(self.server)

    def shrieking(self):
        return self.w.props(*SHRIEKER)["shrieking"] == "true"

    def step(self, entity=None):
        vibrations.step_on(self.server, entity or self.loaded, SHRIEKER)
        return self.shrieking()

    def responses(self):
        return [p for kind, p in self.w.engine.drain_pending_effects() if kind == "shrieker_respond"]

    def respond(self):
        """Deliver the responses the way the server does; darkness has its own test."""
        from network.server import MinecraftServer

        async def no_darkness(server, pos):
            pass
        original, sculk_shrieker.apply_darkness = sculk_shrieker.apply_darkness, no_darkness
        try:
            for payload in self.responses():
                asyncio.run(MinecraftServer._redstone_effect(self.server, "shrieker_respond", payload))
        finally:
            sculk_shrieker.apply_darkness = original
        sounds, self.sounds = self.sounds, []
        return [s for s, *_ in sounds]

    def test_shrieks_for_90_ticks_then_responds(self):
        self.assertTrue(self.step())
        self.tick(89)
        self.assertEqual((self.shrieking(), self.responses()), (True, []))
        self.tick()
        self.assertEqual((self.shrieking(), self.responses()), (False, [{"pos": SHRIEKER, "can_summon": True}]))

    def test_responds_when_removed_while_shrieking(self):
        self.step()
        self.w.set(*SHRIEKER, 0)
        self.assertEqual(self.responses(), [{"pos": SHRIEKER, "can_summon": True}])

    def test_warning_levels_and_replies(self):
        heard = []
        for _ in range(5):
            self.assertTrue(self.step())
            self.tick(90)
            heard += self.respond()
            self.assertFalse(self.step())           # 200 ticks of cooldown after a warning
            self.tick(110)
        self.assertEqual(heard, [f"minecraft:entity.warden.{s}" for s in (
            "nearby_close", "nearby_closer", "nearby_closest", "listening_angry", "listening_angry")])

    def test_only_players_set_it_off(self):
        item = SimpleNamespace(kind="item", item_name="minecraft:stone")
        self.assertFalse(self.step(SimpleNamespace(kind="mob")))
        self.assertFalse(self.step(item))
        item.thrower = self.loaded
        self.assertTrue(self.step(item))

    def test_without_warnings(self):
        """It still shrieks, but nobody is warned and it does not respond."""
        for change in ("placed by hand", "peaceful", "gamerule"):
            with self.subTest(change=change):
                self.setUp()
                if change == "placed by hand":
                    self.w.set(*SHRIEKER, 0)
                    self.w.set(*SHRIEKER, S("sculk_shrieker"))
                elif change == "peaceful":
                    self.server.config["difficulty"] = "peaceful"
                else:
                    self.server.gamerules["doWardenSpawning"] = False
                self.assertTrue(self.step())
                self.tick(90)
                self.assertEqual((self.respond(), tracker_of(self.loaded).warning_level), ([], 0))

    def test_players_nearby_share_the_level(self):
        def player(x, mode="survival", level=0):
            return SimpleNamespace(x=x, y=64.0, z=0.5, gamemode=mode, loaded_chunks=set(), protocol_version=0,
                                   warden_spawn_tracker=WardenSpawnTracker(5, level, 0))
        near, far, watching = player(10.0, level=2), player(30.0), player(4.0, "spectator")
        self.server.get_online_players = lambda: [self.loaded, near, far, watching]
        self.step()
        self.assertEqual([tracker_of(p).to_list() for p in (self.loaded, near, far, watching)],
                         [[0, 3, 200], [0, 3, 200], [5, 0, 0], [5, 0, 0]])

    def test_level_drops_every_10_minutes(self):
        tracker = WardenSpawnTracker(0, 2, 0)
        for _ in range(12000):
            tracker.tick()
        self.assertEqual(tracker.to_list(), [12000, 2, 0])
        tracker.tick()
        self.assertEqual(tracker.to_list(), [0, 1, 0])

    def test_hears_a_sensor_only_when_a_player_set_it_off(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        for entity, heard in ((None, False), (SimpleNamespace(kind="mob"), False), (self.loaded, True)):
            post_at_block(self.server, "block_change", (0, 64, 2), entity)
            self.assertEqual(self.ticks_until_active(), 2)
            self.assertFalse(self.shrieking())
            self.tick(4)                            # the click travels 4 blocks
            self.assertEqual(self.shrieking(), heard)
            self.tick(45)

    def test_darkness_for_survival_players_near(self):
        from handlers.play import effects
        given = []

        async def apply(conn, instances):
            given.extend((conn, i.effect, i.amplifier, i.duration, i.ambient, i.show_particles) for i in instances)
            for i in instances:
                effects.container_of(conn).add(i, target=conn)
        original, effects.apply_effects = effects.apply_effects, apply
        self.addCleanup(setattr, effects, "apply_effects", original)
        far = SimpleNamespace(x=60.0, y=64.0, z=0.0, gamemode="survival")
        creative = SimpleNamespace(x=0.0, y=64.0, z=0.0, gamemode="creative")
        self.server.get_online_players = lambda: [self.loaded, far, creative]
        asyncio.run(sculk_shrieker.apply_darkness(self.server, SHRIEKER))
        self.assertEqual(given, [(self.loaded, "darkness", 0, 260, False, False)])
        asyncio.run(sculk_shrieker.apply_darkness(self.server, SHRIEKER))      # 260 ticks left: not renewed
        self.assertEqual(len(given), 1)
        self.loaded.effects.get("darkness").duration = 199
        asyncio.run(sculk_shrieker.apply_darkness(self.server, SHRIEKER))
        self.assertEqual(len(given), 2)

    def test_tracker_is_saved_with_the_player(self):
        from world import storage
        state = {"username": "a", "inventory": {"slots": {}, "ender_chest": {}}, "warden_spawn_tracker": [7, 3, 20]}
        root = storage.player_state_to_nbt(state)
        self.assertEqual(root["warden_spawn_tracker"],
                         {"ticks_since_last_warning": 7, "warning_level": 3, "cooldown_ticks": 20})
        self.assertEqual(storage.player_nbt_to_state(
            {"warden_spawn_tracker": root["warden_spawn_tracker"]})["warden_spawn_tracker"], [7, 3, 20])


class ActorTest(_Case):
    """Events of the redstone engines carry the player who used the block."""

    def setUp(self):
        super().setUp()
        self.events = []
        original = vibrations.post
        vibrations.post = lambda server, event, point, entity=None, state=None: self.events.append((event, entity))
        self.addCleanup(setattr, vibrations, "post", original)

    def test_button_and_what_it_drives(self):
        w, player = self.w, self.loaded
        w.set(1, 64, 0, S("oak_trapdoor"))
        w.set(0, 64, 0, S("stone_button", face="floor"))
        self.events.clear()
        w.engine.on_player_interact(0, 64, 0, player)
        self.assertEqual(self.events, [("block_open", None), ("block_activate", player)])
        self.events.clear()
        w.tick(20)
        self.assertEqual({entity for _, entity in self.events}, {None})
        self.assertIn("block_deactivate", [e for e, _ in self.events])

    def test_pressure_plate(self):
        self.w.set(0, 64, 0, S("stone_pressure_plate"))
        self.loaded.x = self.loaded.z = 0.5
        self.events.clear()
        self.w.engine.on_entity_move(0, 64, 0, self.loaded)
        self.assertEqual(self.events, [("block_activate", self.loaded)])


class NativeShriekerTest(ShriekerTest):
    native = True


class NativeActorTest(ActorTest):
    native = True


class EntityMovementTest(_Case):
    def setUp(self):
        super().setUp()
        self.events = []
        original = vibrations.post
        vibrations.post = lambda server, event, point, entity=None, state=None: self.events.append((event, state))
        self.addCleanup(setattr, vibrations, "post", original)

    def entity(self, kind, y=64.0, on_ground=True):
        entity = SimpleNamespace(kind=kind, entity_id=4, age_ticks=0, alive=True, x=0.5, y=y, z=0.5, vx=0.0, vy=0.0,
                                 vz=0.0, on_ground=on_ground, item_name="minecraft:stone")
        self.move(entity)
        return entity

    def move(self, entity, **to):
        entity.__dict__.update(to)
        vibrations.entities_moved(self.server, [entity])

    def walk(self, entity, blocks):
        for _ in range(int(blocks / 0.25)):
            self.move(entity, x=entity.x + 0.25)
        events, self.events = self.events, []
        return events

    def test_mobs_step_and_items_do_not(self):
        self.assertEqual(self.walk(self.entity("mob"), 9.5), [("step", S("stone"))] * 5)
        for kind in ("item", "orb", "tnt"):
            self.assertEqual(self.walk(self.entity(kind), 9.5), [], kind)

    def test_everything_lands(self):
        for kind in ("mob", "item", "orb", "tnt"):
            entity = self.entity(kind, y=66.0, on_ground=False)
            self.move(entity, y=65.0)
            self.move(entity, y=64.0, on_ground=True)
            self.assertEqual(self.events, [("hit_ground", S("stone"))], kind)
            self.events.clear()

    def test_splash(self):
        self.w.set(0, 64, 0, S("water"))
        entity = self.entity("item", y=65.5, on_ground=False)
        self.move(entity, y=64.5)
        self.move(entity, y=64.2)
        self.assertEqual(self.events, [("splash", None)])

    def test_resting_item_presses_a_sensor(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        entity = self.entity("item", y=64.5)
        entity.age_ticks = 1
        self.server.__dict__.pop("_vibrations", None)
        self.move(entity)
        self.assertNotIn(SENSOR, vibrations._state_of(self.server).data)
        entity.age_ticks = 4
        self.move(entity)
        self.assertIn(SENSOR, vibrations._state_of(self.server).data)


class WoolItemTest(_Case):
    def test_wool_items_are_silent(self):
        self.w.set(*SENSOR, S("sculk_sensor"))
        for name, heard in (("red_wool", False), ("red_carpet", False), ("stone", True)):
            self.server.__dict__.pop("_vibrations", None)
            item = SimpleNamespace(kind="item", item_name="minecraft:" + name)
            post_at_block(self.server, "hit_ground", (3, 64, 0), item)
            self.assertEqual(SENSOR in vibrations._state_of(self.server).data, heard, name)


class ByHandTest(unittest.TestCase):
    """The events of using a block: (event, by the player?, affected block or None)."""

    def setUp(self):
        import test_block_entities
        self.t = test_block_entities.BlockEntityTests()
        self.t.setUp()
        self.addCleanup(self.t.tearDown)
        self.events = []
        original = vibrations.post

        def post(server, event, point, entity=None, state=None):
            self.events.append((event, entity is not None, None if state is None else self.t.a.name_of(state)[10:]))
        vibrations.post = post
        self.addCleanup(setattr, vibrations, "post", original)

    def use(self, block, item=None, face=2, cursor=(0.5, 0.5, 0.0), nbt=None, **props):
        self.t.put(block, **props)
        self.events.clear()
        conn = self.t.conn("minecraft:" + item if item else None, 1, nbt=nbt)
        self.t.use(conn, face, cursor)
        return self.events

    def test_events(self):
        by, no = True, False
        cases = (
            ("flower_pot", "poppy", {}, [("block_change", by, None)]),
            ("potted_poppy", None, {}, [("block_change", by, None)]),
            ("pumpkin", "shears", {}, [("shear", by, None)]),
            ("sweet_berry_bush", None, {"age": "3"}, [("block_change", by, "sweet_berry_bush")]),
            ("cave_vines", None, {"berries": "true"}, [("block_change", by, "cave_vines")]),
            ("beehive", "shears", {"honey_level": "5"}, [("shear", by, None)]),
            ("beehive", "glass_bottle", {"honey_level": "5"}, [("fluid_pickup", by, None)]),
            ("cauldron", "water_bucket", {}, [("fluid_place", no, None)]),
            ("water_cauldron", "bucket", {"level": "3"}, [("fluid_pickup", no, None)]),
            ("water_cauldron", "glass_bottle", {"level": "3"},
             [("block_change", no, "water_cauldron"), ("fluid_pickup", no, None)]),
            ("respawn_anchor", "glowstone", {}, [("block_change", by, "respawn_anchor")]),
            ("jukebox", "music_disc_cat", {}, [("block_change", no, "jukebox"), ("block_change", by, "jukebox")]),
            ("decorated_pot", "stone", {}, [("block_change", by, None)]),
            ("campfire", "beef", {}, [("block_change", by, "campfire")]),
            ("chiseled_bookshelf", "book", {"facing": "north"}, [("block_change", no, "chiseled_bookshelf")]),
            ("lectern", "writable_book", {}, [("block_change", by, "lectern")]),
            ("daylight_detector", None, {}, [("block_change", by, "daylight_detector")]),
            ("tnt", "flint_and_steel", {}, [("prime_fuse", by, None)]),
            ("composter", None, {"level": "8"}, [("block_change", by, "composter")]),
            ("cake", None, {"bites": "0"}, [("eat", by, None)]),
            ("cake", None, {"bites": "6"}, [("eat", by, None), ("block_destroy", by, None)]),
        )
        for block, item, props, expected in cases:
            with self.subTest(block=block, item=item, **props):
                self.assertEqual(self.use(block, item, **props), expected)

    def test_bell(self):
        self.assertIn(("block_change", True, None),
                      self.use("bell", attachment="floor", facing="north", cursor=(0.5, 0.5, 0.0)))

    def test_equipment(self):
        from world.inventory import ItemStack
        conn = self.t.conn()
        inv = conn.inventory_obj

        def change(slot, item, count=1):
            before = vibrations.equipment(conn)
            inv.set_slot(slot, ItemStack("minecraft:" + item, count) if item else None)
            self.events.clear()
            vibrations.post_equipment(None, conn, before)
            return [e for e, *_ in self.events]
        self.assertEqual(change(36, "iron_helmet"), ["equip"])
        self.assertEqual(change(36, "iron_helmet"), [])
        self.assertEqual(change(36, None), ["unequip"])
        self.assertEqual(change(40, "torch"), ["unequip"])      # held, but not equipment
        self.assertEqual(change(40, "torch", 5), [])
        self.assertEqual(change(40, "shield"), ["equip"])
        self.assertEqual(change(3, "iron_helmet"), [])

    def test_minecart(self):
        from world.minecart import dismount, hurt_minecart, mount
        cart = SimpleNamespace(x=0.5, y=64.0, z=0.5, kind="minecart", passenger=None, container=None, damage=0.0,
                               hurt_time=0, hurt_dir=1, alive=True, metadata={})
        player = self.t.conn()
        self.assertTrue(mount(cart, player, self.t.server))
        dismount(player, self.t.server)
        hurt_minecart(self.t.server, cart, 1.0, False, player)
        self.assertEqual([(e, by) for e, by, _ in self.events],
                         [("entity_mount", True), ("entity_dismount", True), ("entity_damage", True)])


if __name__ == "__main__":
    unittest.main()
