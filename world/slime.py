"""Slimes (net.minecraft.world.entity.monster.Slime, 1.21.1): size, jumping, splitting and where they spawn."""

from __future__ import annotations

import math
import random

SURFACE_BIOMES = frozenset({"minecraft:swamp", "minecraft:mangrove_swamp"})     # #allows_surface_slime_spawns
_MASK = (1 << 48) - 1
_rng = random.Random()


def set_size(mob, size: int, heal: bool) -> None:
    """Slime.setSize"""
    mob.size = max(1, min(127, int(size)))
    for name, value in (("max_health", mob.size ** 2), ("movement_speed", 0.2 + 0.1 * mob.size),
                        ("attack_damage", mob.size)):
        mob.attributes.set_base("generic." + name, value)
    if heal:
        mob.set_health(mob.max_health)


def profile(mob) -> dict:
    """What depends on the size: the box, the reach (Mob.isWithinMeleeAttackRange) and the experience. The
    smallest slimes do no damage."""
    width = 0.52 * mob.size
    return {"height": width, "width": width, "xp": (mob.size, mob.size),
            "attack_range": width / 2 + 0.3 + 0.828 if mob.size > 1 else 0.0}


def goals(mob, server) -> bool:
    """The goals and the MoveControl: turn while on the ground, jump every 10 to 30 ticks, 3 times as often with a
    target."""
    target = mob._find_chase_target(server)
    if target is not None and abs(target.y - mob.y) > 4.0:
        target = None
    mob.target_username = None if target is None else target.username
    if target is not None:
        mob.yaw = math.degrees(math.atan2(-(target.x - mob.x), target.z - mob.z))
    elif mob.on_ground:
        mob.wander_cooldown -= 1
        if mob.wander_cooldown <= 0:
            mob.wander_cooldown = 40 + _rng.randrange(60)
            mob.yaw = float(_rng.randrange(360))
    speed = mob.attributes.value("generic.movement_speed")
    angle = math.radians(mob.yaw)
    ahead = -math.sin(angle), math.cos(angle)
    if not mob.on_ground:                           # LivingEntity.travel in the air
        mob.vx, mob.vz = (v * 0.91 + a * speed * 0.02 for v, a in zip((mob.vx, mob.vz), ahead))
        mob.airborne = True
        return True
    if mob.airborne:
        mob.airborne = False
        _sound(mob, server, "squish")
        server.entity_manager.mob_events.append(("moved", mob))
    mob.vx = mob.vz = 0.0
    mob.jump_delay -= 1
    if mob.jump_delay < 0:
        mob.jump_delay = (_rng.randrange(20) + 10) // (1 if target is None else 3)
        mob.vy = 0.42 + 0.08                        # _apply_physics takes the gravity off first
        mob.vx, mob.vz = (a * speed * speed for a in ahead)
        _sound(mob, server, "jump")
    return True


def _sound(mob, server, name: str) -> None:
    from .sculk_shrieker import SOUND_SOURCE_HOSTILE
    pitch = ((_rng.random() - _rng.random()) * 0.2 + 1.0) * (1.4 if mob.size <= 1 else 0.8)
    server.entity_manager.mob_events.append(
        ("sound", mob, f"entity.slime.{name}{'_small' if mob.size <= 1 else ''}", 0.4 * mob.size, pitch,
         SOUND_SOURCE_HOSTILE))


def split(mob, server) -> list:
    """Slime.remove: a dead slime leaves 2 to 4 of half its size."""
    if mob.size <= 1:
        return []
    from .animals import _announce
    children = []
    for i in range(2 + _rng.randrange(3)):
        dx, dz = ((n - 0.5) * 0.52 * mob.size / 2 for n in (i % 2, i // 2))
        child = server.entity_manager.create_mob(mob.x + dx, mob.y + 0.5, mob.z + dz, mob.mob_type)
        set_size(child, mob.size // 2, True)
        child.yaw = _rng.random() * 360.0
        child.persistent, child.custom_name = mob.persistent, mob.custom_name
        child.ai_enabled, child.invulnerable = mob.ai_enabled, mob.invulnerable
        _announce(server, child)
        children.append(child)
    return children


# ---------------------------------------------------------------- spawning

def _int(value: int) -> int:
    return (value + (1 << 31)) % (1 << 32) - (1 << 31)


def is_slime_chunk(seed: int, cx: int, cz: int) -> bool:
    """WorldgenRandom.seedSlimeChunk(cx, cz, seed, 987234911).nextInt(10) == 0, with java.util.Random"""
    mixed = seed + _int(cx * cx * 4987142) + _int(cx * 5947611) + _int(cz * cz) * 4392871 + _int(cz * 389711)
    state = ((mixed ^ 987234911) ^ 0x5DEECE66D) & _MASK
    while True:
        state = (state * 0x5DEECE66D + 0xB) & _MASK
        bits = state >> 17
        if bits - bits % 10 + 9 < 1 << 31:
            return bits % 10 == 0


def may_spawn(seed: int, biome: str | None, x: int, y: int, z: int, light: int, moon: float, rng) -> bool:
    """Slime.checkSlimeSpawnRules. ``light``: the brightness a mob sees."""
    if (biome in SURFACE_BIOMES and 50 < y < 70 and rng.random() < 0.5 and rng.random() < moon
            and light <= rng.randrange(8)):
        return True
    return rng.randrange(10) == 0 and y < 40 and is_slime_chunk(seed, x >> 4, z >> 4)
