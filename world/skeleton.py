"""Skeletons, strays and bogged with a bow (RangedBowAttackGoal and AbstractSkeleton, 1.21.1). Without a bow they
fight hand to hand like other monsters."""

from __future__ import annotations

import math
import random

from . import hunting
from .enderman import PLAYER_EYES
from .fleeing import avoid, mobs_by_type, nearest_seen
from .mob_equipment import OFF, holds_bow, item

EYE_HEIGHT = 1.74
RADIUS_SQUARED = 15.0 ** 2
DRAW_TICKS = 20
# the effect their arrows carry: Stray.getArrow, Bogged.getArrow
ARROW_EFFECTS = {"stray": ("slowness", 600), "bogged": ("poison", 100)}
_rng = random.Random()


def goals(mob, server) -> bool:
    speed = float(mob.profile["speed"])
    if avoid(mob, server, _wolf_near, speed, speed * 1.2):
        _stop(mob)
        return True
    if not holds_bow(mob):
        mob.aiming, mob.draw_ticks = False, None
        return hunting.goals(mob, server)
    if mob.draw_ticks is not None:
        mob.draw_ticks += 1
    target = hunting.find_target(mob, server)
    if target is None:
        _stop(mob)
        mob._tick_wander(server)
        return True
    mob.aiming = True
    distance = mob.distance_squared_to(target.x, target.y, target.z)
    seen = hunting.sees(mob, target, server)
    if seen != (mob.see_time > 0):
        mob.see_time = 0
    mob.see_time += 1 if seen else -1
    if distance <= RADIUS_SQUARED and mob.see_time >= 20:
        mob.strafe_time += 1
        if mob.strafe_time >= 20:
            if _rng.random() < 0.3:
                mob.strafe_left = not mob.strafe_left
            if _rng.random() < 0.3:
                mob.strafe_back = not mob.strafe_back
            mob.strafe_time = 0
        if distance > RADIUS_SQUARED * 0.75:
            mob.strafe_back = False
        elif distance < RADIUS_SQUARED * 0.25:
            mob.strafe_back = True
        _strafe(mob, target, server)
    else:
        from .animals import _walk_to
        _walk_to(mob, target, 1.0, 1.0, server)
        mob.strafe_time = -1
    mob._look_at(target.x, target.y + PLAYER_EYES - EYE_HEIGHT, target.z)
    if mob.draw_ticks is not None:
        if not seen and mob.see_time < -hunting.FORGET_TICKS:
            mob.draw_ticks = None
        elif seen and mob.draw_ticks >= DRAW_TICKS:
            shoot(mob, target, server, mob.draw_ticks)
            mob.draw_ticks = None
            mob.shot_wait = _interval(mob, server)
    else:
        mob.shot_wait -= 1
        if mob.shot_wait <= 0 and mob.see_time >= -hunting.FORGET_TICKS:
            mob.draw_ticks = 0
    return True


def _wolf_near(mob, server):
    wolves = mobs_by_type(server).get("wolf")
    return nearest_seen(mob, wolves, 6.0, server, 3.0) if wolves else None


def _stop(mob) -> None:
    mob.aiming, mob.draw_ticks, mob.see_time, mob.shot_wait = False, None, 0, -1


def _interval(mob, server) -> int:
    """getAttackInterval and getHardAttackInterval"""
    hard = str(server.config.get("difficulty", "normal")).lower() == "hard"
    return (20 if hard else 40) + (30 if mob.mob_type == "bogged" else 0)


def _strafe(mob, target, server) -> None:
    """MoveControl.strafe with half the speed in each direction; forward where there is no ground to stand on"""
    from .entities import _is_solid
    dx, dz = target.x - mob.x, target.z - mob.z
    distance = math.hypot(dx, dz) or 1.0
    dx, dz = dx / distance, dz / distance
    forward, left = (-0.5 if mob.strafe_back else 0.5), (0.5 if mob.strafe_left else -0.5)
    speed = float(mob.profile["speed"])
    vx, vz = (dx * forward + dz * left) * speed, (dz * forward - dx * left) * speed
    ahead = math.floor(mob.x + vx * 8), math.floor(mob.y - 0.1), math.floor(mob.z + vz * 8)
    if not any(_is_solid(server.get_block_at(ahead[0], ahead[1] - down, ahead[2])) for down in range(2)):
        vx, vz = dx * speed, dz * speed
    mob.vx, mob.vz = vx, vz


def shoot(mob, target, server, ticks: int) -> None:
    """AbstractSkeleton.performRangedAttack"""
    from .arrows import bow_power, create, is_arrow, triangle
    from .effects import EffectInstance
    from .inventory import ItemStack
    from .sculk_shrieker import SOUND_SOURCE_HOSTILE
    ammo = item(mob, OFF)
    ammo = ammo.copy() if ammo is not None and is_arrow(ammo.item_id) else ItemStack("minecraft:arrow", 1)
    arrow = create(server, mob.x, mob.y + EYE_HEIGHT - 0.1, mob.z, ammo, mob.equipment[0], mob)
    difficulty = {"peaceful": 0, "easy": 1, "hard": 3}.get(str(server.config.get("difficulty", "normal")).lower(), 2)
    arrow.base_damage = bow_power(ticks) * 2.0 + triangle(_rng, difficulty * 0.11, 0.57425)
    if mob.mob_type in ARROW_EFFECTS and arrow.variant == "arrow":
        effect, duration = ARROW_EFFECTS[mob.mob_type]
        arrow.effects.append(EffectInstance(effect, 0, duration))
    dx, dz = target.x - mob.x, target.z - mob.z
    height = 1.5 if getattr(target, "sneaking", False) else 1.8
    dy = target.y + height / 3.0 - arrow.y
    arrow.shoot(dx, dy + math.hypot(dx, dz) * 0.2, dz, 1.6, 14 - difficulty * 4)
    server.entity_manager.mob_events.append(
        ("sound", mob, "entity.skeleton.shoot", 1.0, 1.0 / (_rng.random() * 0.4 + 0.8), SOUND_SOURCE_HOSTILE))
