"""Endermen (net.minecraft.world.entity.monster.EnderMan, 1.21.1): stare, teleport, water. They do not carry blocks."""

from __future__ import annotations

import math
import random

EYE_HEIGHT = 2.55
PLAYER_EYES = 1.62
_rng = random.Random()


def goals(mob, server) -> bool:
    if mob.age_ticks % 10 == 0:                     # LivingEntity.isSensitiveToWater; hurt once per 10 ticks
        from .monsters import is_wet
        if is_wet(mob, server):
            server.entity_manager.mob_events.append(("burn", mob, "minecraft:drown"))
    target = _target(mob, server)
    if target is not None and mob.age_ticks >= mob.target_since + 600:
        from .monsters import in_sunlight
        if in_sunlight(mob, server):
            set_target(mob, None)
            teleport(mob, server)
            target = None
    if target is None:
        _watch_for_stares(mob, server)
        mob._tick_wander(server)
        return True
    distance = mob.distance_squared_to(target.x, target.y, target.z)
    if is_looking_at(target, mob, server) and distance <= 256.0:
        mob.vx = mob.vz = 0.0                       # EndermanFreezeWhenLookedAt
        mob._look_at(target.x, target.y + PLAYER_EYES - EYE_HEIGHT, target.z)
        if distance < 16.0:
            teleport(mob, server)
        mob.far_ticks = 0
        return True
    if distance > 256.0:
        mob.far_ticks += 1
        if mob.far_ticks >= 30 and teleport_towards(mob, target, server):
            mob.far_ticks = 0
            return True
    from .animals import _walk_to
    _walk_to(mob, target, 1.5, 1.0, server)         # movement speed 0.3 + 0.15 while attacking
    return True


def _target(mob, server):
    if mob.target_username is None:
        return None
    for player in server.get_online_players():
        if player.username == mob.target_username:
            reach = float(mob.profile["follow_range"])
            if (_attackable(player)
                    and mob.distance_squared_to(player.x, player.y, player.z) <= reach * reach):
                return player
    set_target(mob, None)
    return None


def _attackable(player) -> bool:
    return player.gamemode not in ("creative", "spectator") and not getattr(player, "_dead", False)


def set_target(mob, player) -> None:
    """EnderMan.setTarget"""
    mob.target_username = None if player is None else player.username
    mob.target_since = mob.age_ticks if player is not None else 0
    mob.stared_at = None
    mob.stare_ticks = mob.far_ticks = 0
    mob.creepy = player is not None
    if player is None:
        mob.stared = False


def _watch_for_stares(mob, server) -> None:
    """EndermanLookForPlayerGoal: 5 ticks after a player starts to look at it, it attacks."""
    reach = float(mob.profile["follow_range"]) ** 2
    looking = [p for p in server.get_online_players()
               if _attackable(p) and mob.distance_squared_to(p.x, p.y, p.z) <= reach and is_looking_at(p, mob, server)]
    if not looking:
        mob.stared_at, mob.stare_ticks = None, 0
        return
    player = min(looking, key=lambda p: mob.distance_squared_to(p.x, p.y, p.z))
    if mob.stared_at != player.username:
        mob.stared_at, mob.stare_ticks, mob.stared = player.username, 0, True
    mob.stare_ticks += 1
    if mob.stare_ticks > 5:
        set_target(mob, player)
        mob.stared = True


def is_looking_at(player, mob, server) -> bool:
    """EnderMan.isLookingAtMe"""
    inventory = getattr(player, "inventory_obj", None)
    helmet = None if inventory is None else inventory.get_slot(39)
    if helmet is not None and not helmet.is_empty and helmet.item_id == "minecraft:carved_pumpkin":
        return False
    eyes = player.x, player.y + PLAYER_EYES, player.z
    dx, dy, dz = mob.x - eyes[0], mob.y + EYE_HEIGHT - eyes[1], mob.z - eyes[2]
    distance = math.sqrt(dx * dx + dy * dy + dz * dz)
    if distance < 1.0e-4:
        return False
    yaw, pitch = math.radians(player.yaw), math.radians(player.pitch)
    look = -math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch)
    if (look[0] * dx + look[1] * dy + look[2] * dz) / distance <= 1.0 - 0.025 / distance:
        return False
    from .entities import _is_passable
    from .vibrations import traverse_blocks
    return all(_is_passable(server.get_block_at(*block))
               for block in traverse_blocks(eyes, (mob.x, mob.y + EYE_HEIGHT, mob.z)))


# ---------------------------------------------------------------- teleporting

def teleport(mob, server) -> bool:
    return _teleport_to(mob, server, mob.x + (_rng.random() - 0.5) * 64.0, mob.y + _rng.randrange(64) - 32,
                        mob.z + (_rng.random() - 0.5) * 64.0)


def teleport_towards(mob, target, server) -> bool:
    away = mob.x - target.x, mob.y + 1.45 - (target.y + PLAYER_EYES), mob.z - target.z
    length = math.sqrt(sum(v * v for v in away)) or 1.0
    ax, ay, az = (v / length * 16.0 for v in away)
    return _teleport_to(mob, server, mob.x + (_rng.random() - 0.5) * 8.0 - ax, mob.y + _rng.randrange(16) - 8 - ay,
                        mob.z + (_rng.random() - 0.5) * 8.0 - az)


def _teleport_to(mob, server, x: float, y: float, z: float) -> bool:
    """Down to the first solid block; not into water and only where it fits."""
    from .entities import _is_passable
    from .random_ticks import _has_fluid
    bx, by, bz = math.floor(x), min(319, math.floor(y)), math.floor(z)
    storage = getattr(server, "entity_storage", None)
    if storage is not None and (bx >> 4, bz >> 4) not in storage.active:
        return False
    while by > -64 and _is_passable(server.get_block_at(bx, by, bz)):
        by -= 1
    ground = server.get_block_at(bx, by, bz)
    if ground is None or _is_passable(ground) or _has_fluid(ground):
        return False
    for up in range(1, 4):
        state = server.get_block_at(bx, by + up, bz)
        if by + up < 320 and (not _is_passable(state) or _has_fluid(state)):
            return False
    events = server.entity_manager.mob_events
    _sound(mob, events)
    mob.x, mob.y, mob.z = x, by + 1.0, z
    mob.vx = mob.vy = mob.vz = 0.0
    mob.target_x = mob.target_y = mob.target_z = None
    _sound(mob, events)
    events.append(("moved", mob))
    return True


def _sound(mob, events: list) -> None:
    from types import SimpleNamespace
    from .sculk_shrieker import SOUND_SOURCE_HOSTILE
    place = SimpleNamespace(x=mob.x, y=mob.y, z=mob.z)
    events.append(("sound", place, "entity.enderman.teleport", 1.0, 1.0, SOUND_SOURCE_HOSTILE))


def hurt(mob, server, attacker) -> None:
    """HurtByTargetGoal, and the teleport after damage that no living thing did"""
    if attacker is not None:
        if _attackable(attacker):
            set_target(mob, attacker)
    elif _rng.randrange(10) != 0:
        teleport(mob, server)
