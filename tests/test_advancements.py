"""Advancements (1.12+): progress from the inventory, commands, saving, and the 1.21.1 packet layout."""

import asyncio
import json
import struct
import tempfile
import types
import unittest
from pathlib import Path

import handlers.play.blocks as hb
from protocol.data_types import read_varint, write_position, write_varint
from protocol.text import plain_text
from world import advancements as adv
from world.advancement_triggers import fire
from world.inventory import ItemStack


class _FakeConn(types.SimpleNamespace):
    async def send_packet(self, packet_id, payload):
        self.sent.append((packet_id, payload))


def _conn(items=(), uuid="0f0e0d0c-0b0a-0908-0706-050403020100", pv=767):
    slots = [None] * 36
    for i, item in enumerate(items):
        slots[i] = ItemStack(item, 1)
    return _FakeConn(
        username="Steve", uuid=uuid, protocol_version=pv,
        inventory_obj=types.SimpleNamespace(slots=slots, get_slot=lambda i: slots[i] if i < len(slots) else None),
        advancement_progress=None, sent=[], x=0.5, y=70.0, z=0.5,
    )


def _server(world_dir: Path):
    async def _noop(*a, **k):
        return None
    return types.SimpleNamespace(
        world_storage=types.SimpleNamespace(world_dir=world_dir), get_block_at=lambda x, y, z: 0,
        broadcast_system_message=lambda *a, **k: None,
    )


class ProgressTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.server = _server(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()
        adv._pending.clear()

    def test_tree_is_connected(self):
        self.assertEqual(adv.BY_KEY["story/root"].parent, None)
        for a in adv.ADVANCEMENTS:
            if a.parent is not None:
                self.assertIn(a.parent, adv.BY_KEY)

    def completed(self, conn):
        return {key for key in conn.advancement_progress if adv.is_complete(conn, key)}

    def test_inventory_grants_criteria_and_completes(self):
        for items, wanted in ((["minecraft:cobblestone"], {"story/mine_stone"}),
                              (["minecraft:blackstone"], {"story/mine_stone"}),           # a tag
                              (["minecraft:diamond"], {"story/mine_diamond"}),
                              (["minecraft:iron_boots"], {"story/obtain_armor"}),          # any one piece
                              (["minecraft:netherite_boots"], set()),                      # all four are needed
                              ([f"minecraft:netherite_{n}" for n in ("helmet", "chestplate", "leggings", "boots")],
                               {"nether/netherite_armor"})):
            conn = _conn(items)
            conn.advancement_progress = {}
            adv.check_player(self.server, conn)
            self.assertEqual(self.completed(conn), wanted, items)

    def test_the_data_is_the_vanilla_tree(self):
        self.assertEqual(len(adv.ADVANCEMENTS), 122)
        self.assertEqual([a.key for a in adv.ROOTS],
                         ["adventure/root", "end/root", "husbandry/root", "nether/root", "story/root"])
        for a in adv.ADVANCEMENTS:
            names = {name for group in a.requirements for name in group}
            self.assertEqual(names, set(a.criteria), a.key)

    def test_layout(self):
        places = {(a.key.split("/")[0], a.x, a.y) for a in adv.ADVANCEMENTS}
        self.assertEqual(len(places), len(adv.ADVANCEMENTS))                 # nothing overlaps
        for a in adv.ADVANCEMENTS:
            self.assertGreaterEqual(a.y, 0.0)
            if a.parent is not None:
                self.assertEqual(a.x, adv.BY_KEY[a.parent].x + 1)
            if a.children:                                                   # in the middle of its children
                ys = [c.y for c in a.children]
                self.assertAlmostEqual(a.y, (min(ys) + max(ys)) / 2, places=4, msg=a.key)
        for tab in adv.ROOTS:                                                # siblings and cousins keep a distance
            rows = {}
            for a in [tab] + adv.descendants(tab.key):
                rows.setdefault(a.x, []).append(a.y)
            for ys in rows.values():
                ys.sort()
                self.assertTrue(all(q - p >= 0.999 for p, q in zip(ys, ys[1:])))

    def test_visibility(self):
        conn = _conn()
        conn.advancement_progress = {}
        self.assertEqual(adv.visible(conn), set())
        conn.advancement_progress = {"story/root": {"crafting_table": 1}}
        self.assertEqual(adv.visible(conn), {"story/root", "story/mine_stone", "story/upgrade_tools"})
        # a completed one shows the way to it
        conn.advancement_progress = {"story/mine_diamond": {"diamond": 1}}
        self.assertEqual(adv.visible(conn), {
            "story/root", "story/mine_stone", "story/upgrade_tools", "story/smelt_iron", "story/iron_tools",
            "story/mine_diamond", "story/shiny_gear", "story/enchant_item"})
        # hidden ones stay out of sight until they are done
        conn.advancement_progress = {"adventure/root": {"killed_something": 1}}
        self.assertNotIn("adventure/voluntary_exile", adv.visible(conn))
        conn.advancement_progress["adventure/voluntary_exile"] = {"voluntary_exile": 1}
        self.assertIn("adventure/voluntary_exile", adv.visible(conn))

    def test_from_until_through(self):
        conn = _conn()
        conn.advancement_progress = {}
        n = asyncio.run(adv.apply(self.server, conn, "grant", "from", "story/upgrade_tools"))
        expected = {"story/upgrade_tools"} | {a.key for a in adv.descendants("story/upgrade_tools")}
        self.assertEqual(set(conn.advancement_progress), expected)
        self.assertIn("story/shiny_gear", expected)
        self.assertEqual(n, len(expected))
        conn.advancement_progress = {}
        asyncio.run(adv.apply(self.server, conn, "grant", "through", "story/upgrade_tools"))
        self.assertEqual(set(conn.advancement_progress), {"story/root", "story/mine_stone",
                                                          "story/upgrade_tools"})
        asyncio.run(adv.apply(self.server, conn, "revoke", "everything"))
        self.assertEqual(conn.advancement_progress, {})

    def test_only_criterion_and_revoke(self):
        conn = _conn()
        conn.advancement_progress = {}
        asyncio.run(adv.apply(self.server, conn, "grant", "only", "story/obtain_armor", "iron_boots"))
        self.assertEqual(list(conn.advancement_progress["story/obtain_armor"]), ["iron_boots"])
        # one piece of armour is enough (the requirement is an OR of the four pieces)
        self.assertTrue(adv.is_complete(conn, "story/obtain_armor"))
        asyncio.run(adv.apply(self.server, conn, "revoke", "only", "story/obtain_armor"))
        self.assertNotIn("story/obtain_armor", conn.advancement_progress)

    def test_unknown_advancement_is_rejected(self):
        conn = _conn()
        conn.advancement_progress = {}
        with self.assertRaises(ValueError):
            asyncio.run(adv.apply(self.server, conn, "grant", "only", "story/nope"))

    def test_save_and_load_round_trip(self):
        conn = _conn(["minecraft:stone_pickaxe"])
        conn.advancement_progress = {}
        adv.check_player(self.server, conn)
        path = Path(self._tmp.name) / "advancements" / f"{conn.uuid}.json"
        path.parent.mkdir()
        path.write_text('{"minecraft:recipes/misc/x": {"criteria": {}, "done": false}}')
        adv.save(self.server, conn)
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data["minecraft:story/upgrade_tools"]
        self.assertTrue(entry["done"])
        self.assertRegex(entry["criteria"]["stone_pickaxe"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}$")
        self.assertEqual(data["DataVersion"], 3955)
        self.assertIn("minecraft:recipes/misc/x", data)

        fresh = _conn(uuid=conn.uuid)
        adv.load(self.server, fresh)
        self.assertEqual({k: {n: t // 1000 for n, t in c.items()} for k, c in conn.advancement_progress.items()},
                         {k: {n: t // 1000 for n, t in c.items()} for k, c in fresh.advancement_progress.items()})

    def test_files_of_older_versions(self):
        cleaned = adv._clean({"minecraft:story/root": {"criteria": {"crafting_table": 5, "bogus": 1}},
                              "minecraft:adventure/enchant_item": {"criteria": {"enchanted_item": 7}},
                              "minecraft:adventure/kill_a_mob": {"criteria": {"killed_mob": 8}},
                              "minecraft:nope/x": {"criteria": {"a": 1}}, "story/mine_stone": "bad", "DataVersion": 1})
        self.assertEqual(cleaned, {"story/root": {"crafting_table": 5}, "story/enchant_item": {"enchanted_item": 7},
                                   "adventure/kill_a_mob": {"minecraft:zombie": 8}})


def _decode_update(data: bytes) -> dict:
    """Read an advancements packet with the 1.21.1 layout; fails if the layout is off."""
    from protocol.nbt import decode_nbt
    from world.inventory import decode_slot_entry

    def string(pos):
        n, pos = read_varint(data, pos)
        return data[pos:pos + n].decode("utf-8"), pos + n

    def boolean(pos):
        return data[pos] != 0, pos + 1

    reset, pos = boolean(0)
    count, pos = read_varint(data, pos)
    entries = []
    for _ in range(count):
        ident, pos = string(pos)
        has_parent, pos = boolean(pos)
        parent = None
        if has_parent:
            parent, pos = string(pos)
        has_display, pos = boolean(pos)
        display = None
        if has_display:
            title, pos = decode_nbt(data, pos, with_type=True, with_name=False)
            desc, pos = decode_nbt(data, pos, with_type=True, with_name=False)
            icon, pos = decode_slot_entry(data, pos)
            frame, pos = read_varint(data, pos)
            flags, = struct.unpack_from(">i", data, pos)
            pos += 4
            background = None
            if flags & 1:
                background, pos = string(pos)
            x, y = struct.unpack_from(">ff", data, pos)
            pos += 8
            display = {"title": title, "desc": desc, "icon": icon.item_id, "frame": frame,
                       "flags": flags, "background": background, "x": x, "y": y}
        groups, pos = read_varint(data, pos)
        requirements = []
        for _ in range(groups):
            k, pos = read_varint(data, pos)
            group = []
            for _ in range(k):
                name, pos = string(pos)
                group.append(name)
            requirements.append(group)
        telemetry, pos = boolean(pos)
        entries.append({"id": ident, "parent": parent, "display": display,
                        "requirements": requirements, "telemetry": telemetry})
    removed, pos = read_varint(data, pos)
    removed_ids = []
    for _ in range(removed):
        name, pos = string(pos)
        removed_ids.append(name)
    progress_count, pos = read_varint(data, pos)
    progress = {}
    for _ in range(progress_count):
        ident, pos = string(pos)
        criteria_count, pos = read_varint(data, pos)
        criteria = {}
        for _ in range(criteria_count):
            name, pos = string(pos)
            obtained, pos = boolean(pos)
            when = None
            if obtained:
                when, = struct.unpack_from(">q", data, pos)
                pos += 8
            criteria[name] = when
        progress[ident] = criteria
    return {"reset": reset, "entries": entries, "removed": removed_ids,
            "progress": progress, "end": pos}


class EventTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.announced = []
        self.server = types.SimpleNamespace(
            world_storage=types.SimpleNamespace(world_dir=Path(self._tmp.name)),
            broadcast_system_message=lambda text, **k: self.announced.append(text),
        )
        adv._pending.clear()

    def tearDown(self):
        self._tmp.cleanup()
        adv._pending.clear()

    def player(self, *items):
        conn = _conn(items)
        conn.advancement_progress = {}
        conn.x = conn.y = conn.z = 0.0
        return conn

    def kill(self, conn, mob_type):
        fire(conn, "player_killed_entity", self.server, entity=types.SimpleNamespace(
            kind="mob", mob_type=mob_type, x=60.0, y=0.0, z=0.0))

    def test_kills(self):
        conn = self.player()
        self.kill(conn, "skeleton")
        self.assertTrue(adv.is_complete(conn, "adventure/root"))
        self.assertTrue(adv.is_complete(conn, "adventure/kill_a_mob"))
        self.assertEqual(list(conn.advancement_progress["adventure/kill_all_mobs"]), ["minecraft:skeleton"])
        self.assertNotIn("adventure/sniper_duel", conn.advancement_progress)       # that needs a projectile
        conn = self.player()
        self.kill(conn, "pig")
        self.assertEqual(set(conn.advancement_progress), {"adventure/root"})

    def test_event_before_join_is_ignored(self):
        self.kill(_conn(), "zombie")          # no progress loaded yet
        self.assertEqual(adv._pending, [])

    def test_flush_sends_only_what_is_new(self):
        conn = self.player()
        asyncio.run(adv.send_full(conn))
        self.kill(conn, "zombie")
        asyncio.run(adv.flush(self.server))
        self.assertEqual(len(conn.sent), 2)                  # one update for both advancements
        got = _decode_update(conn.sent[1][1])
        self.assertFalse(got["reset"])
        ids = [e["id"] for e in got["entries"]]
        self.assertIn("minecraft:adventure/kill_a_mob", ids)
        self.assertIn("minecraft:adventure/kill_all_mobs", ids)
        self.assertIsNotNone(got["progress"]["minecraft:adventure/kill_a_mob"]["minecraft:zombie"])
        # the tab itself is not announced, like in vanilla
        text, = self.announced
        self.assertEqual(text["translate"], "chat.type.advancement.task")
        self.assertEqual(plain_text(text), "Steve has made the advancement [Monster Hunter]")
        asyncio.run(adv.flush(self.server))                  # nothing pending: nothing sent
        self.assertEqual(len(conn.sent), 2)
        # what the client has is not added again: its children would lose their parent
        self.kill(conn, "spider")
        asyncio.run(adv.flush(self.server))
        got = _decode_update(conn.sent[2][1])
        self.assertEqual((got["entries"], got["removed"]), ([], []))
        self.assertEqual(list(got["progress"]), ["minecraft:adventure/kill_all_mobs"])

    def test_revoking_removes_from_the_screen(self):
        conn = self.player()
        asyncio.run(adv.apply(self.server, conn, "grant", "only", "story/root"))
        asyncio.run(adv.apply(self.server, conn, "revoke", "only", "story/root"))
        self.assertEqual(sorted(_decode_update(conn.sent[-1][1])["removed"]),
                         ["minecraft:story/mine_stone", "minecraft:story/root", "minecraft:story/upgrade_tools"])

    def test_game_rule(self):
        self.server.gamerules = {"announceAdvancements": False}
        conn = self.player()
        self.kill(conn, "zombie")
        asyncio.run(adv.flush(self.server))
        self.assertEqual(self.announced, [])

    def test_other_events(self):
        potions = {name.split(":")[1]: 1 for name in
                   adv.BY_KEY["nether/all_potions"].criteria["all_effects"][1]["effects"]}
        for trigger, values, key in (
                ("enchanted_item", {}, "story/enchant_item"),
                ("brewed_potion", {}, "nether/brew_potion"),
                ("consume_item", {"item": ItemStack("minecraft:potion", 1)}, "husbandry/root"),
                ("construct_beacon", {"level": 1}, "nether/create_beacon"),
                ("construct_beacon", {"level": 4}, "nether/create_full_beacon"),
                ("effects_changed", {"effects": potions}, "nether/all_potions"),
                ("fall_from_height", {"start": (0.0, 330.0, 0.0)}, "adventure/fall_from_world_height"),
                ("recipe_crafted", {"recipe": "minecraft:rib_armor_trim_smithing_template_smithing_trim"},
                 "adventure/trim_with_any_armor_pattern"),
                ("crafter_recipe_crafted", {"recipe": "minecraft:crafter"}, "adventure/crafters_crafting_crafters"),
                ("avoid_vibration", {}, "adventure/avoid_vibration")):
            conn = self.player()
            conn.y = -60.0
            fire(conn, trigger, self.server, **values)
            self.assertTrue(adv.is_complete(conn, key), key)
        conn = self.player()
        fire(conn, "construct_beacon", self.server, level=1)
        self.assertFalse(adv.is_complete(conn, "nether/create_full_beacon"))
        effects = dict(list(potions.items())[1:])
        fire(conn, "effects_changed", self.server, effects=effects)
        self.assertFalse(adv.is_complete(conn, "nether/all_potions"))


class WorldTests(unittest.TestCase):
    """Through the real use-item-on packet."""

    def setUp(self):
        from tools.block_audit import Auditor
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, _ = self.a.world()

    def tearDown(self):
        self._ctx.__exit__(None, None, None)
        adv._pending.clear()

    def use(self, item, blocks, at, face=1):
        for pos, (name, props) in blocks.items():
            self.a.put(self.server, *pos, self.a.S(name, **props))
        conn = self.a.conn(None, gamemode="survival", pos=(at[0] + 0.5, at[1] + 1.0, at[2] + 2.5))
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:" + item, 1))
        conn.advancement_progress = {}
        self.a.run(hb._handle_block_place(
            conn, write_varint(0) + write_position(*at) + write_varint(face) + struct.pack(">fff", 0.5, 1.0, 0.5)
            + b"\0" + write_varint(1), self.server))
        return {key for key in conn.advancement_progress if adv.is_complete(conn, key)}

    def test_blocks(self):
        at = (0, 64, 0)
        hive = {at: ("beehive", {"honey_level": "5"}), (0, 63, 0): ("campfire", {"lit": "true"})}
        for item, blocks, wanted in (
                ("wheat_seeds", {at: ("farmland", {})}, {"husbandry/plant_seed"}),
                ("glowstone", {at: ("respawn_anchor", {"charges": "3"})}, {"nether/charge_respawn_anchor"}),
                ("glowstone", {at: ("respawn_anchor", {"charges": "1"})}, set()),
                ("compass", {at: ("lodestone", {})}, {"nether/use_lodestone"}),
                ("glass_bottle", hive, {"husbandry/safely_harvest_honey"}),
                ("glass_bottle", hive | {(0, 63, 0): ("stone", {}), (0, 62, 0): ("stone", {})}, set())):
            self.assertEqual(self.use(item, blocks, at), wanted, (item, blocks))

    def test_opening_or_editing_with_an_item_in_the_hand_is_not_using_it(self):
        at = (0, 64, 0)
        for item, name, props in (("honeycomb", "copper_trapdoor", {}), ("honeycomb", "copper_door", {}),
                                  ("iron_axe", "waxed_copper_trapdoor", {}), ("honeycomb", "oak_sign", {})):
            got = self.use(item, {at: (name, props)}, at)
            self.assertFalse(got & {"husbandry/wax_on", "husbandry/wax_off", "husbandry/make_a_sign_glow"}, name)

    def test_glowing_sign(self):
        from world.block_entities import ensure, sign_side
        at = (0, 64, 0)
        self.assertEqual(self.use("glow_ink_sac", {at: ("oak_sign", {})}, at), set())     # nothing written on it
        for front in (True, False):
            sign_side(ensure(*at, "minecraft:oak_sign"), front)["messages"] = ["a", "", "", ""]
        ensure(*at, "minecraft:oak_sign").editor = None
        self.assertEqual(self.use("glow_ink_sac", {}, at), {"husbandry/make_a_sign_glow"})

    def test_landing_after_creative_flight_is_no_fall(self):
        from handlers.play.join import _update_player_motion_state
        key = "adventure/fall_from_world_height"
        for flying, done in ((False, True), (True, False)):
            conn = self.a.conn(None, gamemode="creative", pos=(0.5, 330.0, 0.5))
            conn.advancement_progress, conn.on_ground, conn.flying, conn.alive = {}, True, flying, True
            for y, ground in ((329.0, False), (-60.0, False), (-60.0, True)):
                self.a.run(_update_player_motion_state(conn, y, ground, self.server))
                conn.y, conn.on_ground = y, ground
            self.assertEqual(key in conn.advancement_progress, done, flying)

    def test_powder_snow(self):
        self.a.put(self.server, 0, 64, 0, self.a.S("powder_snow"))
        conn = self.a.conn(None, gamemode="survival", pos=(0.5, 65.0, 0.5))
        conn.advancement_progress, conn.on_ground = {}, True
        key = "adventure/walk_on_powder_snow_with_leather_boots"
        adv.check_player(self.server, conn)
        self.assertNotIn(key, conn.advancement_progress)
        from handlers.play import _player_window_slot_to_inventory
        conn.inventory_obj.set_slot(_player_window_slot_to_inventory(8), ItemStack("minecraft:leather_boots", 1))
        adv.check_player(self.server, conn)
        self.assertTrue(adv.is_complete(conn, key))


class PacketTests(unittest.TestCase):

    def test_full_packet_round_trips_with_the_1_21_1_layout(self):
        conn = _conn()
        conn.advancement_progress = {"story/root": {"crafting_table": 1700000000000}}
        payload = adv._encode(conn, True, adv.ADVANCEMENTS, ["story/root"], adv.ADVANCEMENTS)
        got = _decode_update(payload)
        self.assertEqual(got["end"], len(payload))            # the layout consumes every byte
        self.assertTrue(got["reset"])
        self.assertEqual([e["id"] for e in got["entries"]], [a.id for a in adv.ADVANCEMENTS])
        entries = {e["id"]: e for e in got["entries"]}
        root = entries["minecraft:story/root"]
        self.assertIsNone(root["parent"])
        self.assertEqual(root["display"]["icon"], "minecraft:grass_block")
        self.assertEqual(root["display"]["title"], {"translate": "advancements.story.root.title"})
        self.assertEqual(root["display"]["flags"], 1)                       # a background, no toast
        self.assertEqual(root["requirements"], [["crafting_table"]])
        beacon = entries["minecraft:nether/create_full_beacon"]
        self.assertEqual((beacon["parent"], beacon["display"]["frame"], beacon["display"]["flags"]),
                         ("minecraft:nether/create_beacon", 2, 2))
        self.assertEqual(entries["minecraft:nether/all_effects"]["display"]["flags"], 6)
        self.assertEqual(got["removed"], ["minecraft:story/root"])
        self.assertEqual(got["progress"]["minecraft:story/root"], {"crafting_table": 1700000000000})
        self.assertEqual(got["progress"]["minecraft:story/mine_stone"], {"get_stone": None})


if __name__ == "__main__":
    unittest.main()
