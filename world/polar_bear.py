"""Polar bears: they leave players alone unless a cub is near or somebody hit one, and hunt foxes (vanilla 1.21.1 PolarBear)."""

from __future__ import annotations

import random

from . import wolf
from .hunting import FORGET_TICKS

WARNING_TICKS = 40
CUB_REACH = 10.0                                    # PolarBearAttackPlayersGoal.getFollowDistance: half of the usual
CUBS = wolf.HURT + 0.5                              # why it fights: between the other reasons in world/wolf.py
CHASE = 1.25 * 1.25                                 # a speed modifier counts twice: world/horse.py
_rng = random.Random()


def hurt(mob, server, attacker) -> None:
    """PolarBearHurtByTargetGoal: cubs run away and call the adults"""
    if attacker is None or mob.age < 0:
        mob.panic_ticks = 40
    if attacker is not None:
        wolf.fight_back(mob, server, attacker, lambda other: other.age >= 0)


def _choose(mob, server) -> None:
    from .enderman import _attackable
    from .fleeing import mobs_by_type, nearest_seen
    if (mob.age_ticks + mob.entity_id) % 2:
        return
    if mob.age >= 0 and mob.prey_why > CUBS and not _rng.randrange(10):
        player = nearest_seen(mob, [p for p in server.get_online_players() if _attackable(p)], CUB_REACH, server)
        if player is not None and any(
                other.age < 0 and abs(other.x - mob.x) <= 8.0 and abs(other.y - mob.y) <= 4.0
                and abs(other.z - mob.z) <= 8.0 for other in mobs_by_type(server).get("polar_bear", ())):
            wolf.attack(mob, player, CUBS)
            return
    if mob.age >= 0:
        wolf.find_angry_at(mob, server)
    if mob.prey is None and not _rng.randrange(5):
        fox = nearest_seen(mob, mobs_by_type(server).get("fox", ()), float(mob.profile["follow_range"]), server)
        if fox is not None:
            wolf.attack(mob, fox, wolf.HUNGRY)


def _fight(mob, server) -> bool:
    """PolarBearMeleeAttackGoal: it stands up before it strikes"""
    from .animals import _queue
    from .mob_physics import width_of
    from .pathfinding import walk
    enemy = mob.prey
    if enemy is None or not wolf.keeps_enemy(mob, server, {CUBS: FORGET_TICKS, wolf.HUNGRY: FORGET_TICKS}, {CUBS: CUB_REACH}):
        mob.standing = False
        return False
    if not walk(mob, server, enemy.x, enemy.y, enemy.z, float(mob.profile["speed"]) * CHASE):
        mob._look_at(enemy.x, enemy.y, enemy.z)
    width = 0.6 if wolf.is_player(enemy) else width_of(enemy)
    if mob.attack_cooldown <= 0 and wolf.can_reach(mob, enemy, server):
        mob.attack_cooldown, mob.standing = 20, False
        _queue(server, ("bite", mob, enemy))
    elif mob.distance_squared_to(enemy.x, enemy.y, enemy.z) < (width + 3.0) ** 2:
        if mob.attack_cooldown <= 0:
            mob.attack_cooldown, mob.standing = 20, False
        if mob.attack_cooldown <= 10:
            mob.standing = True
            if mob.warned <= 0:
                mob.warned = WARNING_TICKS
                _queue(server, ("sound", mob, "entity.polar_bear.warning", 1.0,
                                (_rng.random() - _rng.random()) * 0.2 + 1.0))
    else:
        mob.attack_cooldown, mob.standing = 20, False
    return True


def goals(mob, server) -> bool:
    from . import animals
    mob.warned = max(0, mob.warned - 1)
    wolf.update_anger(mob, server)
    _choose(mob, server)
    if (_fight(mob, server) or ((mob.panic_ticks or mob.panic_to) and animals._panic(mob, server))
            or (mob.age < 0 and animals._follow_parent(mob, server))):
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    mob._tick_passive_ai(server)
    return True
