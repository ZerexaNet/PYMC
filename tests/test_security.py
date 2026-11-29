"""Hostile-client input: packet framing, movement, chat commands and digging speed."""

import asyncio
import types
import unittest
import zlib

from protocol.data_types import write_varint
from protocol import packet as pk


class _Reader:
    """Enough of asyncio.StreamReader for read_packet_async."""

    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    async def readexactly(self, n):
        if self.pos + n > len(self.data):
            raise asyncio.IncompleteReadError(self.data[self.pos:], n)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk


def _compressed_frame(declared: int, body: bytes) -> bytes:
    inner = write_varint(declared) + zlib.compress(body, 9)
    return write_varint(len(inner)) + inner


def _read(frame: bytes, threshold: int = 256):
    return asyncio.run(pk.read_packet_async(_Reader(frame), threshold))


class PacketFramingTests(unittest.TestCase):

    def test_normal_compressed_packet(self):
        body = write_varint(0x12) + b"x" * 1000
        pid, payload = _read(_compressed_frame(len(body), body))
        self.assertEqual((pid, payload), (0x12, b"x" * 1000))

    def test_declared_length_over_8_mib_is_refused(self):
        with self.assertRaises(ValueError):
            _read(_compressed_frame(pk.MAX_DECOMPRESSED_LENGTH + 1, b"\x00" * 10))

    def test_bomb_is_not_inflated_past_the_declared_length(self):
        # 64 MiB of zeros compresses to ~64 KB; the packet claims 1000 bytes.
        bomb = b"\x00" * (64 * 1024 * 1024)
        with self.assertRaises(ValueError):
            _read(_compressed_frame(1000, bomb))

    def test_declared_length_below_threshold_is_refused(self):
        body = write_varint(0x01) + b"a" * 10
        with self.assertRaises(ValueError):
            _read(_compressed_frame(len(body), body), threshold=256)

    def test_corrupt_zlib_data_is_a_value_error(self):
        inner = write_varint(500) + b"\x78\x9c not zlib at all"
        with self.assertRaises(ValueError):
            _read(write_varint(len(inner)) + inner)


class _Conn:
    def __init__(self):
        self.username, self.gamemode = "Steve", "survival"
        self.x = self.y = self.z = 0.0
        self.yaw = self.pitch = 0.0
        self.version_handler = None
        self.teleport_id = 0
        self.sent, self.kicked = [], []

    async def send_packet(self, pid, payload):
        self.sent.append(pid)

    async def disconnect(self, reason):
        self.kicked.append(reason)


class MovementTests(unittest.TestCase):

    def test_position_limits(self):
        from handlers.play.movement import _valid_position, _valid_rotation
        self.assertTrue(_valid_position(1.5, 64.0, -2e7))
        self.assertFalse(_valid_position(float("nan"), 64.0, 0.0))
        self.assertFalse(_valid_position(0.0, float("inf"), 0.0))
        self.assertFalse(_valid_position(3.0e7 + 1, 64.0, 0.0))
        self.assertFalse(_valid_rotation(float("nan"), 0.0))

    def test_teleport_hack_is_put_back(self):
        from handlers.play.movement import _moved_too_quickly
        conn = _Conn()
        self.assertFalse(asyncio.run(_moved_too_quickly(conn, 3.0, 0.0, 4.0)))   # 5 blocks: fine
        self.assertTrue(asyncio.run(_moved_too_quickly(conn, 500.0, 0.0, 0.0)))
        self.assertEqual(conn.sent, [0x40])                                      # position resync

    def test_spectators_may_move_fast(self):
        from handlers.play.movement import _moved_too_quickly
        conn = _Conn()
        conn.gamemode = "spectator"
        self.assertFalse(asyncio.run(_moved_too_quickly(conn, 500.0, 0.0, 0.0)))

    def test_nan_position_packet_kicks(self):
        import struct
        from handlers.play.movement import _handle_player_position
        conn = _Conn()
        payload = struct.pack(">ddd", float("nan"), 64.0, 0.0) + b"\x01"
        asyncio.run(_handle_player_position(conn, payload, server=None))
        self.assertEqual(len(conn.kicked), 1)
        self.assertEqual(conn.x, 0.0)


class ContainerRangeTests(unittest.TestCase):

    def _conn(self, x):
        conn = _Conn()
        conn.protocol_version, conn.entity_id = 767, 7
        conn.x, conn.y, conn.z = x, 64.0, 0.5
        conn._open_container_pos = (0, 64, 0)
        conn._open_window_id = 3
        conn._open_container_type = "block"
        return conn

    def test_walking_away_closes_the_window(self):
        from handlers.play.movement import _check_open_container
        conn = self._conn(20.0)
        asyncio.run(_check_open_container(conn, server=None))
        self.assertEqual(conn.sent, [0x12])
        self.assertIsNone(conn._open_window_id)
        self.assertIsNone(conn._open_container_pos)

    def test_nearby_keeps_it_open(self):
        from handlers.play.movement import _check_open_container
        conn = self._conn(5.0)
        asyncio.run(_check_open_container(conn, server=None))
        self.assertEqual(conn.sent, [])
        self.assertEqual(conn._open_window_id, 3)


class ChatCommandTests(unittest.TestCase):

    def test_overlong_command_kicks(self):
        from protocol.data_types import write_string
        from handlers.play.chat import _handle_chat_command
        conn = _Conn()
        asyncio.run(_handle_chat_command(conn, write_string("say " + "a" * 300), server=None))
        self.assertEqual(len(conn.kicked), 1)

    def test_control_characters_kick(self):
        from protocol.data_types import write_string
        from handlers.play.chat import _handle_chat_command
        conn = _Conn()
        asyncio.run(_handle_chat_command(conn, write_string("say §chi"), server=None))
        self.assertEqual(len(conn.kicked), 1)


def _item(name, efficiency=0):
    from world.inventory import ItemStack
    nbt = {"enchantments": {"efficiency": efficiency}} if efficiency else {}
    return ItemStack("minecraft:" + name, 1, 0, nbt)


class MiningSpeedTests(unittest.TestCase):
    """Numbers from the minecraft.wiki breaking-speed formula."""

    def test_hand_and_tools_on_stone(self):
        from world.mining import destroy_progress
        self.assertAlmostEqual(destroy_progress("minecraft:stone", None), 1 / 1.5 / 100)
        self.assertAlmostEqual(destroy_progress("minecraft:stone", _item("wooden_pickaxe")), 2 / 1.5 / 30)
        self.assertAlmostEqual(destroy_progress("minecraft:stone", _item("diamond_pickaxe", 5)),
                               (8 + 26) / 1.5 / 30)

    def test_wrong_tier_cannot_harvest(self):
        from world.mining import destroy_progress
        self.assertAlmostEqual(destroy_progress("minecraft:obsidian", _item("diamond_pickaxe")), 8 / 50 / 30)
        self.assertAlmostEqual(destroy_progress("minecraft:obsidian", _item("iron_pickaxe")), 6 / 50 / 100)

    def test_wrong_tool_kind(self):
        from world.mining import destroy_progress
        self.assertAlmostEqual(destroy_progress("minecraft:oak_log", _item("diamond_pickaxe")), 1 / 2 / 30)
        self.assertAlmostEqual(destroy_progress("minecraft:oak_log", _item("diamond_axe")), 8 / 2 / 30)

    def test_instant_and_unbreakable(self):
        from world.mining import destroy_progress
        self.assertGreaterEqual(destroy_progress("minecraft:short_grass", None), 1.0)
        self.assertEqual(destroy_progress("minecraft:bedrock", _item("netherite_pickaxe", 5)), 0.0)
        # efficiency V + haste II diamond pickaxe mines stone instantly (vanilla "instamine")
        self.assertGreaterEqual(destroy_progress("minecraft:stone", _item("diamond_pickaxe", 5), haste_level=2), 1.0)

    def test_finish_check(self):
        from world.mining import finish_allowed
        p = 2 / 1.5 / 30          # wooden pickaxe on stone: 23 ticks
        self.assertFalse(finish_allowed(p, 0.0))
        self.assertFalse(finish_allowed(p, 0.5))      # 10 ticks: 49 %
        self.assertTrue(finish_allowed(p, 0.8))       # 16 ticks: 75 %
        self.assertTrue(finish_allowed(1.0, 0.0))


if __name__ == "__main__":
    unittest.main()
