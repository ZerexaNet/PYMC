"""Parrots on the shoulders of players (Player.setEntityOnShoulder, removeEntitiesOnShoulder, 1.21.1).

``conn.shoulders`` is [left, right]: the saved data of a mob, or None. While it sits there the mob does not exist.
"""

from __future__ import annotations

import math
import random

LEFT, RIGHT = 19, 20                                # entity data of a player
STAY_TICKS = 20
_rng = random.Random()


def of(conn) -> list:
    return getattr(conn, "shoulders", None) or [None, None]


def put(conn, mob, server) -> bool:
    from .entity_nbt import save
    from .mob_physics import in_water
    if (conn.gamemode == "spectator" or getattr(conn, "flying", False) or getattr(conn, "vehicle", None) is not None
            or getattr(conn, "_dead", False) or not conn.on_ground or in_water(conn, server)):
        return False
    shoulders = of(conn)
    if None not in shoulders:
        return False
    tag = {"id": "minecraft:" + mob.mob_type, **save(mob)}
    side = shoulders.index(None)
    conn.shoulders = [tag if k == side else old for k, old in enumerate(shoulders)]
    conn.shoulders_since, conn.shoulders_sent = server.entity_manager.tick_stamp, False
    conn.shoulders_peak = conn.y
    return True


def release(conn, server) -> None:
    """removeEntitiesOnShoulder"""
    from .entities import MOB_PROFILES
    from .entity_nbt import load_mob
    shoulders, manager = of(conn), server.entity_manager
    if shoulders == [None, None] or manager.tick_stamp < getattr(conn, "shoulders_since", -STAY_TICKS) + STAY_TICKS:
        return
    conn.shoulders, conn.shoulders_sent = [None, None], False
    for tag in shoulders:
        kind = str((tag or {}).get("id", "")).removeprefix("minecraft:")
        if kind not in MOB_PROFILES:
            continue
        mob = manager.create_mob(conn.x, conn.y + 0.7, conn.z, kind)
        load_mob(mob, tag)
        mob.x, mob.y, mob.z, mob.on_ground = conn.x, conn.y + 0.7, conn.z, False
        mob.vx = mob.vy = mob.vz = 0.0
        server._pending_entity_spawns.append(mob.entity_id)


def entity_data(conn) -> bytes:
    """Both shoulders as entity data (serializer 16: compound tag)"""
    from protocol.data_types import write_ubyte, write_varint
    from protocol.nbt import encode_nbt
    return b"".join(write_ubyte(index) + write_varint(16) + encode_nbt(tag or {})
                    for index, tag in zip((LEFT, RIGHT), of(conn)))


async def tick(server) -> None:
    """Player.aiStep: what makes them leave, and what they say"""
    from .mob_physics import in_water
    for conn in server.get_online_players():
        shoulders = of(conn)
        if shoulders != [None, None]:
            if conn.on_ground or conn.y > getattr(conn, "shoulders_peak", -math.inf):
                conn.shoulders_peak = conn.y
            if conn.shoulders_peak - conn.y > 0.5 or getattr(conn, "flying", False) or in_water(conn, server):
                release(conn, server)
            else:
                for tag in shoulders:
                    await _talk(conn, server, tag)
        if not getattr(conn, "shoulders_sent", True):
            conn.shoulders_sent = True
            await _send(conn, server)


async def _talk(conn, server, tag) -> None:
    """playShoulderEntityAmbientSound"""
    from .animals import play_sound
    from .parrot import imitation, voice
    from .snbt import number
    if tag is None or number(tag.get("Silent")) or _rng.randrange(200):
        return
    sound = imitation(server, conn)
    await play_sound(server, conn, sound or "entity.parrot.ambient", 0.7 if sound else 1.0, voice(), 7)


async def _send(conn, server) -> None:
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    payload = write_varint(conn.entity_id) + entity_data(conn) + write_ubyte(0xFF)
    for player in server.get_online_players():
        if player.protocol_version == 767 and (player is conn or conn.entity_id in player.tracked_players):
            await player.send_packet(get_clientbound_packet(767, "entity_metadata"), payload)
