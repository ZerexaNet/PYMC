"""Players on vehicles: getting on and off, and the horses they steer (vanilla 1.21.1).

Minecarts move by themselves (world/minecart.py). A horse with a saddle is moved by the client of its rider: Move
Vehicle tells the server where it is, and the server checks that.
"""

from __future__ import annotations

import logging
import math
import struct

from . import horse, minecart

logger = logging.getLogger("PyMC.Riding")
# the passenger attachment of the vehicle minus the 0.6 of the player
SEAT = {"horse": 1.44375 - 0.6, "donkey": 1.1125 - 0.6, "mule": 1.2125 - 0.6, "llama": 1.37 - 0.6, "trader_llama": 1.37 - 0.6}
BEHIND = {"llama": 0.3, "trader_llama": 0.3}         # and how far behind the middle it is
PLAYER_WIDTH, PLAYER_HEIGHT = 0.6, 1.8
MAX_MOVE = 10.0                                     # in one tick, all packets together: "moved too quickly"
SAFE_FALL, FALL_FACTOR = "generic.safe_fall_distance", "generic.fall_damage_multiplier"


async def get_on(mob, player, server) -> bool:
    """doPlayerRide and Entity.startRiding"""
    from handlers.play.entities import broadcast_passengers
    from .vibrations import post
    if (mob.passenger is not None or getattr(player, "vehicle", None) is not None or getattr(player, "sneaking", False)
            or mob.health <= 0):
        return False
    mob.grazing = mob.rearing = 0
    mob.passenger, mob.throws_off, mob.fallen, mob.last_fall = player, False, 0.0, 0.0
    mob.nav.stop()
    player.vehicle, player.vehicle_input = mob, (0.0, 0.0)
    _seat(mob, player)
    post(server, "entity_mount", (mob.x, mob.y, mob.z), player)
    await broadcast_passengers(server, mob)
    return True


async def get_off(player, server, move: bool = True) -> None:
    """Entity.stopRiding. ``move``: put the player beside the vehicle."""
    from handlers.play.entities import broadcast_passengers
    vehicle = minecart.dismount(player, server)
    if vehicle is None:
        return
    await broadcast_passengers(server, vehicle)
    if move:
        from commands.vanilla.essentials import teleport
        place = ((vehicle.x, vehicle.y + 0.7, vehicle.z) if vehicle.kind == "minecart"
                 else dismount_place(vehicle, player, server))
        await teleport(server, player, *place)


def _seat(mob, player) -> None:
    yaw, behind = math.radians(mob.yaw), BEHIND.get(mob.mob_type, 0.0)
    player.x, player.z = mob.x + math.sin(yaw) * behind, mob.z - math.cos(yaw) * behind
    player.y = mob.y + SEAT.get(mob.mob_type, 0.0)
    player.fall_start_y = player.y


def dismount_place(mob, player, server) -> tuple[float, float, float]:
    """AbstractHorse.getDismountLocationForPassenger: right of it, else left, else where it stands"""
    from .mob_physics import collisions, width_of
    far, half = (width_of(mob) + PLAYER_WIDTH + 1.0e-5) / 2.0, PLAYER_WIDTH / 2
    right = 90.0 if getattr(player, "main_hand", 1) == 1 else -90.0
    for turn in (right, -right):
        yaw = math.radians(mob.yaw + turn)
        dx, dz = -math.sin(yaw), math.cos(yaw)
        scale = far / max(abs(dx), abs(dz))
        x, z = mob.x + dx * scale, mob.z + dz * scale
        bx, bz = math.floor(x), math.floor(z)
        by, top = math.floor(mob.y), mob.y + float(mob.profile["height"]) + 0.75
        while by < top:
            floor = _floor_height(server, bx, by, bz)
            if by + floor > top:
                break
            if floor < 1.0:                         # DismountHelper.isBlockFloorValid
                y = by + floor
                if not collisions(server, x - half, y + 1.0e-7, z - half, x + half, y + PLAYER_HEIGHT, z + half):
                    return x, y, z
            by += 1
    return mob.x, mob.y, mob.z


def _floor_height(server, x: int, y: int, z: int) -> float:
    """BlockGetter.getBlockFloorHeight; infinite when there is nothing to stand on"""
    from .block_shapes import collision_boxes
    state = server.get_block_at(x, y, z)
    boxes = collision_boxes(state) if state is not None else ((0, 0, 0, 1, 1, 1),)
    if boxes:
        return max(box[4] for box in boxes)
    state = server.get_block_at(x, y - 1, z)
    top = max((box[4] for box in collision_boxes(state)), default=0.0) if state is not None else 1.0
    return top - 1.0 if top >= 1.0 else math.inf


# ---------------------------------------------------------------- every tick

async def tick(server) -> None:
    """Passengers go where their vehicle goes, and leave it when it or they are gone."""
    manager = server.entity_manager
    for player in server.get_online_players():
        await _check_menu(player, server)
        vehicle = getattr(player, "vehicle", None)
        if vehicle is None:
            continue
        dead = getattr(player, "_dead", False)
        gone = (not vehicle.alive or getattr(vehicle, "health", 1) <= 0
                or manager.get_entity(vehicle.entity_id) is not vehicle)
        if dead or gone or vehicle.passenger is not player or getattr(vehicle, "throws_off", False):
            vehicle.throws_off = False
            await get_off(player, server, move=not dead)
            continue
        if vehicle.kind == "mob":
            _seat(vehicle, player)
        _stream_chunks(player, server)


def _stream_chunks(player, server) -> None:
    chunk = math.floor(player.x) >> 4, math.floor(player.z) >> 4
    if getattr(player, "_vehicle_chunk", None) != chunk:
        player._vehicle_chunk = chunk
        from handlers.play.chunks import _schedule_chunk_stream_update
        _schedule_chunk_stream_update(player, server)


# ---------------------------------------------------------------- steering

async def handle_move_vehicle(player, payload: bytes, server) -> None:
    """ServerGamePacketListenerImpl.handleMoveVehicle"""
    from .mob_physics import collide, is_free
    mob = getattr(player, "vehicle", None)
    if len(payload) < 32 or mob is None or not getattr(mob, "steered", False) or mob.health <= 0:
        return
    x, y, z, yaw, pitch = struct.unpack(">dddff", payload[:32])
    if not all(math.isfinite(value) for value in (x, y, z, yaw, pitch)):
        return
    way = x - mob.x, y - mob.y, z - mob.z
    stamp = server.entity_manager.tick_stamp
    before = mob.ridden[1] if mob.ridden[0] == stamp else 0.0
    mob.ridden = stamp, before + math.hypot(*way)   # refused moves count as well: each one costs a search for blocks
    if mob.ridden[1] > MAX_MOVE:
        if before <= MAX_MOVE:
            logger.warning("%s's %s moved too quickly", player.username, mob.mob_type)
        await _send_back(player, mob)
        return
    free = is_free(server, mob, mob.x, mob.y, mob.z, 0.0625)
    dx, new_y, dz, landed = collide(server, mob, way[0], way[1] - 1.0e-6, way[2])
    off = y - new_y if abs(y - new_y) >= 0.5 else 0.0                       # a jump, a step or a slab may differ a little
    wrong = (way[0] - dx) ** 2 + off ** 2 + (way[2] - dz) ** 2 > 0.0625
    if free and (wrong or not is_free(server, mob, x, y, z, 0.0625)):
        await _send_back(player, mob)
        return
    mob.x, mob.y, mob.z, mob.yaw, mob.pitch = x, y, z, yaw % 360.0, max(-90.0, min(90.0, pitch))
    mob.vx = mob.vy = mob.vz = 0.0
    mob.on_ground, mob.support = landed, None
    _seat(mob, player)
    _stream_chunks(player, server)
    await _fall(mob, way[1], player, server)


async def _send_back(player, mob) -> None:
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(player.protocol_version, "vehicle_move")
    if pid is not None:
        await player.send_packet(pid, struct.pack(">dddff", mob.x, mob.y, mob.z, mob.yaw, mob.pitch))


async def _fall(mob, dy: float, player, server) -> None:
    """Entity.checkFallDamage and AbstractHorse.causeFallDamage: the rider gets hurt as much as the horse. The
    last tick of a fall does not count, unless it is longer than a fall can be after the tick before."""
    from .mob_physics import in_water
    if in_water(mob, server):
        mob.fallen = mob.last_fall = 0.0
    elif not mob.on_ground:
        mob.last_fall = max(0.0, -dy)
        mob.fallen += mob.last_fall
        return
    fallen = mob.fallen + max(0.0, -dy - mob.last_fall - 1.0)
    mob.fallen = mob.last_fall = 0.0
    if fallen > 1.0:
        horse._sound(mob, server, "entity.horse.land", 0.4)
    damage = math.ceil((fallen - mob.attributes.value(SAFE_FALL)) * mob.attributes.value(FALL_FACTOR))
    if damage <= 0:
        return
    from handlers.play.combat import _broadcast_entity_hurt, damage_mob
    from handlers.play.join import _damage_player
    killed = damage_mob(server, mob, float(damage), damage_type="minecraft:fall")
    await _broadcast_entity_hurt(server, mob.entity_id, mob.x, mob.z, damage_type="minecraft:fall", dead=killed)
    if player.gamemode not in ("creative", "spectator"):
        await _damage_player(player, float(damage), "摔落", server)


def start_jump(player, power: int, server) -> None:
    """handleStartJump: the client does the jump itself"""
    mob = getattr(player, "vehicle", None)
    if power > 0 and getattr(mob, "steered", False):
        horse.rear(mob)
        horse._sound(mob, server, f"entity.{mob.mob_type}.jump", 0.4)


# ---------------------------------------------------------------- the menu

async def open_menu(player, server, mob) -> bool:
    """openCustomInventoryScreen"""
    if getattr(mob, "saddlebags", None) is None or not mob.tame or mob.health <= 0 or mob.passenger not in (None, player):
        return False
    from handlers.play import _handle_close_container
    from protocol.data_types import write_int, write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    from .block_behavior import container_manager
    from .inventory import send_container_content
    pid = get_clientbound_packet(player.protocol_version, "open_horse_window")
    if pid is None:
        return False
    if getattr(player, "_open_window_id", None) is not None:
        await _handle_close_container(player, write_varint(player._open_window_id), server)
    window = container_manager.allocate_window_id()
    player._open_window_id, player._open_container_pos = window, None
    player._open_container_type, player._open_entity_container = "entity", mob.saddlebags
    player._open_horse = mob
    await player.send_packet(pid, write_ubyte(window) + write_varint(horse.columns(mob) if horse.chested(mob) else 0)
                             + write_int(mob.entity_id))
    inventory = player.inventory_obj
    await send_container_content(player, window, list(mob.saddlebags.items)
                                 + [inventory.get_slot(i) for i in (*range(9, 36), *range(9))])
    return True


async def _check_menu(player, server) -> None:
    """HorseInventoryMenu.stillValid"""
    mob = getattr(player, "_open_horse", None)
    if mob is None:
        return
    if getattr(player, "_open_entity_container", None) is not mob.saddlebags:
        player._open_horse = None
        return
    if mob.alive and mob.health > 0 and mob.distance_squared_to(player.x, player.y, player.z) <= 64.0:
        return
    from handlers.play import _handle_close_container
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    player._open_horse, window = None, player._open_window_id
    await player.send_packet(get_clientbound_packet(player.protocol_version, "close_window"), write_ubyte(window))
    await _handle_close_container(player, write_varint(window), server)
