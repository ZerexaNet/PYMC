"""Mob health and attributes as vanilla NBT: /data, /summon, /attribute, saving, and what the client is told."""

import asyncio
import struct
import types
import uuid
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from commands import CommandManager, register_all_vanilla_commands
from handlers.play.combat import damage_mob
from protocol.nbt import NbtByte, NbtDouble, NbtFloat, NbtIntArray, NbtShort, decode_nbt
from protocol.text import plain_text
from world import snbt
from world.entities import EntityManager, MobEntity
from world.entity_nbt import load_mob, save
from world.entity_storage import EntityStorage
from world.storage import AnvilRegion, LinearRegion

try:
    import zstandard  # noqa: F401
    HAS_ZSTD = True
except ImportError:
    HAS_ZSTD = False


def make_server(directory=None, region=AnvilRegion):
    server = types.SimpleNamespace(
        gamerules={}, permissions=types.SimpleNamespace(is_op=lambda name: False), ids=100, players=[], spawn_position=(0, 64, 0), config={}, vibrations=None,
        get_block_at=lambda x, y, z: 0, find_player=lambda name: None, world_time=0, broadcast_system_message=print)
    server.get_online_players = lambda: server.players

    def next_id():
        server.ids += 1
        return server.ids
    server.get_next_entity_id = next_id
    server.entity_manager = EntityManager(server)
    server.world_storage = types.SimpleNamespace(
        world_dir=Path(directory or "."), _region_class=region,
        _region_suffix=".mca" if region is AnvilRegion else ".linear", get_block_at=lambda x, y, z: 0)
    server.command_manager = CommandManager(server)
    register_all_vanilla_commands(server.command_manager)
    return server


class Snbt(unittest.TestCase):
    def test_types_of_literals(self):
        tag = snbt.parse("{a:1b,b:2s,c:3,d:4L,e:5f,f:6d,g:7.5,h:true,i:x-y,j:'q\"',k:[I;1,-2],l:[],m:300b}")
        self.assertEqual([type(v) for v in list(tag.values())[:8]],
                         [NbtByte, NbtShort, int, type(tag["d"]), NbtFloat, NbtDouble, NbtDouble, NbtByte])
        self.assertEqual((tag["i"], tag["j"], tag["l"], tag["m"]), ("x-y", 'q"', [], "300b"))
        self.assertIsInstance(tag["k"], NbtIntArray)

    def test_printing_is_read_back(self):
        text = "{Health:7.5f,Pos:[1.0d,-2.25d,1.0E10d],Tags:[\"a b\"],UUID:[I;1,2,3,4],\"x y\":1b}"
        self.assertEqual(snbt.to_snbt(snbt.parse(text)), text)

    def test_floats_look_like_java(self):
        for value, text in ((20, "20.0"), (0.23, "0.23"), (1e-4, "1.0E-4"), (0.0, "0.0"), (12345678.0, "1.2345678E7")):
            self.assertEqual(snbt.float_text(value), text)

    def test_mistakes(self):
        for text, key in (("{a:", "argument.nbt.expected.value"), ("{a:1}b", "argument.nbt.trailing"),
                          ("[1,2b]", "argument.nbt.list.mixed"), ("{:1}", "argument.nbt.expected.key")):
            with self.assertRaises(snbt.SnbtError) as caught:
                snbt.parse(text)
            self.assertEqual(caught.exception.component["translate"], key)

    def test_paths(self):
        tag = snbt.parse("{a:[{id:x,v:1},{id:y,v:2}],b:{\"c d\":3}}")
        self.assertEqual(snbt.NbtPath("a[{id:y}].v").get(tag), [2])
        self.assertEqual(snbt.NbtPath("a[].v").get(tag), [1, 2])
        self.assertEqual(snbt.NbtPath("a[-1].id").get(tag), ["y"])
        self.assertEqual(snbt.NbtPath("b.\"c d\"").get(tag), [3])
        self.assertEqual(snbt.NbtPath("n.m").set(tag, 4), 1)
        self.assertEqual(tag["n"], {"m": 4})
        self.assertEqual(snbt.NbtPath("a[0]").remove(tag), 1)
        self.assertEqual(len(tag["a"]), 1)


class MobNbt(unittest.TestCase):
    def test_vanilla_names_and_types(self):
        tag = save(MobEntity(1, 0.5, 64, 0.5, "zombie"))
        for key, kind in (("Health", NbtFloat), ("HurtTime", NbtShort), ("HurtByTimestamp", int),
                          ("DeathTime", NbtShort), ("AbsorptionAmount", NbtFloat), ("attributes", list),
                          ("Invulnerable", NbtByte), ("PersistenceRequired", NbtByte), ("UUID", NbtIntArray)):
            self.assertIs(type(tag[key]), kind, key)
        self.assertEqual(tag["Health"].value, 20.0)
        self.assertNotIn("NoAI", tag)
        self.assertEqual(save(MobEntity(2, 0, 0, 0, "sheep"))["Health"].value, 8.0)

    def test_max_health_is_read_before_health(self):
        mob = MobEntity(1, 0, 0, 0, "pig")
        load_mob(mob, snbt.parse("{Health:35f,attributes:[{id:\"minecraft:generic.max_health\",base:40d}]}"))
        self.assertEqual((mob.health, mob.max_health), (35.0, 40.0))
        attribute, = save(mob)["attributes"]
        self.assertEqual((attribute["id"], attribute["base"].value), ("minecraft:generic.max_health", 40.0))

    def test_health_is_limited_by_max_health(self):
        mob = MobEntity(1, 0, 0, 0, "pig")
        load_mob(mob, {"Health": NbtFloat(100.0)})
        self.assertEqual(mob.health, 10.0)
        load_mob(mob, {"Health": 5})                    # any number
        self.assertEqual(mob.health, 5.0)

    def test_modifiers(self):
        mob = MobEntity(1, 0, 0, 0, "pig")
        for key, amount, operation in (("a", 10, "add_value"), ("b", 0.5, "add_multiplied_base"),
                                       ("c", 1, "add_multiplied_total")):
            self.assertTrue(mob.attributes.add_modifier("generic.max_health", key, amount, operation))
        self.assertEqual(mob.max_health, 60.0)          # (10 + 10) * 1.5 * 2
        other = MobEntity(2, 0, 0, 0, "pig")
        load_mob(other, save(mob))
        self.assertEqual(other.max_health, 60.0)
        mob.set_health(60)
        mob.attributes.remove_modifier("generic.max_health", "c")
        self.assertEqual(mob.health, 30.0)              # lowered with the maximum

    def test_everything_survives_a_round_trip(self):
        text = ("{Health:3.5f,AbsorptionAmount:2f,attributes:[{id:\"minecraft:generic.max_absorption\",base:4d}],"
                "CustomName:'\"Bob\"',CustomNameVisible:1b,Silent:1b,NoGravity:1b,Glowing:1b,NoAI:1b,Invulnerable:1b,"
                "PersistenceRequired:1b,Tags:[\"t\"],Color:14b,Sheared:1b,Age:-200,HurtTime:5s,Air:120s,"
                "active_effects:[{id:\"minecraft:speed\",amplifier:1b,duration:600,show_icon:1b}]}")
        wanted = snbt.parse(text)
        mob, again = MobEntity(1, 0, 0, 0, "sheep"), MobEntity(2, 0, 0, 0, "sheep")
        load_mob(mob, wanted)
        load_mob(again, save(mob))
        for tag in (save(mob), save(again)):
            for key, value in wanted.items():
                self.assertTrue(snbt.same(tag[key], value), (key, tag[key]))

    def test_damage(self):
        server = make_server()
        mob = server.entity_manager.create_mob(0, 64, 0, "zombie")
        damage_mob(server, mob, 6)
        tag = save(mob)
        self.assertEqual((tag["Health"].value, tag["HurtTime"].value), (14.0, 10))
        mob.invulnerable_ticks, mob.last_hurt = 0, 0
        mob.attributes.set_base("generic.max_absorption", 10)
        mob.absorption = 4.0
        damage_mob(server, mob, 6)
        self.assertEqual((mob.absorption, mob.health), (0.0, 12.0))
        mob.invulnerable_ticks, mob.invulnerable = 0, True
        self.assertFalse(damage_mob(server, mob, 100))
        self.assertEqual(mob.health, 12.0)


class Commands(unittest.TestCase):
    def setUp(self):
        self.server = make_server()
        self.said = []

    def run_command(self, text):
        self.said.clear()
        with mock.patch("commands.framework.console_output", lambda message: self.said.append(message)):
            return asyncio.run(self.server.command_manager.execute(None, text))

    def summon(self, text):
        self.assertEqual(self.run_command("summon " + text), 1, self.said)
        return self.server.entity_manager.of_kind("mob")[-1]

    def text(self):
        return plain_text(self.said[0])

    def test_summon_with_health(self):
        mob = self.summon('pig 1 64 1 {Health: 15f, attributes: [{id: "generic.max_health", base: 30}], Pos:[9d,9d,9d]}')
        self.assertEqual((mob.health, mob.max_health, mob.x), (15.0, 30.0, 1.0))

    def test_summon_mistakes(self):
        self.assertNotEqual(self.run_command("summon pig 1 64 1 {Health:"), 1)
        self.assertEqual(self.said[0]["translate"], "argument.nbt.expected.value")
        self.assertNotEqual(self.run_command("summon pig 1 64 1 {} x"), 1)
        self.summon("pig 1 64 1 {UUID:[I;1,2,3,4]}")
        self.assertNotEqual(self.run_command("summon pig 1 64 1 {UUID:[I;1,2,3,4]}"), 1)
        self.assertEqual(self.said[0]["translate"], "commands.summon.failed.uuid")
        self.assertEqual(len(self.server.entity_manager.of_kind("mob")), 1)

    def test_data_get(self):
        mob = self.summon("cow 1 64 1")
        damage_mob(self.server, mob, 2.5)
        self.assertEqual(self.run_command("data get entity @e[type=cow,limit=1] Health"), 7)
        self.assertIn("7.5f", self.text())
        self.assertEqual(self.run_command("data get entity @e[type=cow,limit=1] Health 10"), 75)
        self.assertGreater(self.run_command("data get entity @e[type=cow,limit=1]"), 0)
        self.assertIn("Health: 7.5f", self.text())
        self.run_command("data get entity @e[type=cow,limit=1] Nope")
        self.assertEqual(self.said[0]["translate"], "arguments.nbtpath.nothing_found")

    def test_data_changes(self):
        mob = self.summon("cow 1 64 1")
        self.assertEqual(self.run_command("data merge entity @e[type=cow,limit=1] {Health:4f}"), 1)
        self.assertEqual(mob.health, 4.0)
        self.assertNotEqual(self.run_command("data merge entity @e[type=cow,limit=1] {Health:4f}"), 1)
        self.assertEqual(self.said[0]["translate"], "commands.data.merge.failed")
        self.assertEqual(self.run_command("data modify entity @e[type=cow,limit=1] Health set value 6f"), 1)
        self.assertEqual(mob.health, 6.0)
        self.run_command("data merge entity @e[type=cow,limit=1] {NoAI:1b,UUID:[I;1,2,3,4]}")
        self.assertFalse(mob.ai_enabled)
        self.assertNotEqual(mob.uuid_value, uuid.UUID(int=(1 << 96) + (2 << 64) + (3 << 32) + 4))
        self.assertEqual(self.run_command("data remove entity @e[type=cow,limit=1] NoAI"), 1)
        self.assertTrue(mob.ai_enabled)

    def test_attribute(self):
        mob = self.summon("spider 1 64 1")
        target = "attribute @e[type=spider,limit=1] generic.max_health "
        self.assertEqual(self.run_command(target + "get"), 16)
        self.assertEqual(self.run_command(target + "base set 50"), 1)
        self.assertEqual((mob.max_health, mob.health), (50.0, 16.0))
        self.assertEqual(self.run_command(target + "modifier add x:y 1 add_multiplied_total"), 1)
        self.assertEqual(self.run_command(target + "get 2"), 200)
        self.assertNotEqual(self.run_command(target + "modifier add x:y 1 add_value"), 1)
        self.assertEqual(self.run_command(target + "modifier value get x:y 5"), 5)
        self.assertEqual(self.run_command(target + "modifier remove x:y"), 1)
        self.assertEqual(mob.max_health, 50.0)
        self.run_command("attribute @e[type=spider,limit=1] generic.luck get")
        self.assertEqual(self.said[0]["translate"], "commands.attribute.failed.no_attribute")

    def test_selector_nbt(self):
        self.summon("pig 1 64 1 {Health:3f}")
        self.summon("pig 2 64 1")
        self.assertEqual(self.run_command("data get entity @e[type=pig,nbt={Health:3.0f}] Pos[0]"), 1)
        self.assertEqual(self.run_command("data get entity @e[type=pig,nbt=!{Health:3.0f}] Pos[0]"), 2)


class Saving(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def open(self, region=AnvilRegion, **values):
        server = make_server(self.directory, region)
        for key, value in values.items():
            setattr(server, key, value)
        storage = EntityStorage(server)
        storage.update()
        return server, storage

    def test_restart(self):
        for region in (AnvilRegion, LinearRegion) if HAS_ZSTD else (AnvilRegion,):
            server, storage = self.open(region)
            before = len(server.entity_manager.of_kind("mob"))
            mob = server.entity_manager.create_mob(5.5, 64, -3.5, "zombie")
            mob.attributes.set_base("generic.max_health", 40)
            mob.set_health(33)
            storage.save()
            server, _ = self.open(region)
            mobs = server.entity_manager.of_kind("mob")
            self.assertEqual(len(mobs), before + 1)         # the second round also converts the .mca
            again = next(m for m in mobs if m.uuid_value == mob.uuid_value)
            self.assertEqual((again.health, again.max_health, again.x, again.z), (33.0, 40.0, 5.5, -3.5))

    def test_the_file_is_vanilla(self):
        server, storage = self.open()
        server.entity_manager.create_mob(5.5, 64, -3.5, "pig")
        storage.save()
        region = AnvilRegion.read(str(Path(self.directory) / "entities" / "r.0.-1.mca"))
        root, _ = decode_nbt(bytes(region.get_chunk(31 * 32)))
        self.assertEqual((root["DataVersion"], root["Position"].values), (3955, [0, -1]))
        self.assertEqual(root["Entities"][0]["id"], "minecraft:pig")
        for mob in server.entity_manager.of_kind("mob"):
            server.entity_manager.remove_entity(mob.entity_id)
        storage.save()
        self.assertEqual(self.open()[0].entity_manager.of_kind("mob"), [])          # it does not come back

    def test_leaving_and_coming_back(self):
        server, storage = self.open()
        player = types.SimpleNamespace(loaded_chunks={(50, 50)})
        server.players.append(player)
        storage.update()
        server.entity_manager.create_mob(50 * 16 + 1, 64, 50 * 16 + 1, "sheep").set_health(2)
        player.loaded_chunks = set()
        storage.update()
        self.assertEqual(server.entity_manager.of_kind("mob"), [])
        player.loaded_chunks = {(50, 50)}
        storage.update()
        self.assertEqual([m.health for m in server.entity_manager.of_kind("mob")], [2.0])

    def test_unknown_entities_stay(self):
        server, storage = self.open()
        villager = snbt.parse("{id:\"minecraft:villager\",Pos:[1d,64d,1d],UUID:[I;1,2,3,4],Offers:{}}")
        storage._write((0, 0), [villager])
        storage.active.clear()
        storage.update()
        server.entity_manager.create_mob(1, 64, 1, "pig")
        storage.save()
        _, storage = self.open()
        self.assertTrue(snbt.same(storage.active[(0, 0)], [villager]))

    def test_a_damaged_file_is_kept(self):
        folder = Path(self.directory) / "entities"
        folder.mkdir()
        (folder / "r.0.0.mca").write_bytes(b"\x01" * 9000)
        with self.assertLogs("PyMC.世界", "ERROR"):
            server, storage = self.open()
            storage.update()
        server.entity_manager.create_mob(1, 64, 1, "pig")
        storage.save()
        self.assertTrue((folder / "r.0.0.mca").exists())
        self.assertTrue((folder / "r.0.0.mca.corrupt").exists())


class Client(unittest.TestCase):
    def test_health_is_sent_and_updated(self):
        from handlers.play.entities import build_mob_data, sync_mob_state
        server = make_server()
        mob = server.entity_manager.create_mob(0, 64, 0, "pig")
        sent = []

        async def send_packet(packet, payload):
            sent.append((packet, payload))
        server.players.append(types.SimpleNamespace(protocol_version=767, tracked_entities={mob.entity_id},
                                                    send_packet=send_packet))
        self.assertIn(b"\x09\x03" + struct.pack(">f", 10.0), build_mob_data(mob))
        asyncio.run(sync_mob_state(server))
        sent.clear()
        asyncio.run(sync_mob_state(server))
        self.assertEqual(sent, [])
        damage_mob(server, mob, 4)
        asyncio.run(sync_mob_state(server))
        (packet, payload), = sent
        self.assertEqual(packet, 0x58)
        self.assertTrue(payload.endswith(b"\x09\x03" + struct.pack(">f", 6.0) + b"\xff"))
        sent.clear()
        mob.attributes.set_base("generic.max_health", 24)
        asyncio.run(sync_mob_state(server))
        packet, payload = sent[1]
        self.assertEqual((packet, payload), (0x75, bytes([mob.entity_id, 1, 18]) + struct.pack(">d", 24.0) + b"\0"))


if __name__ == "__main__":
    unittest.main()
