"""Monsters that fight hand to hand: whom they see, and the way there (NearestAttackableTargetGoal, MeleeAttackGoal)."""

from __future__ import annotations

from .enderman import PLAYER_EYES, _attackable

FORGET_TICKS = 60
FORGET_ATTACKER_TICKS = 300
EYES = {"creeper": 1.445, "spider": 0.65, "wolf": 0.68, "rabbit": 0.425, "sheep": 1.235, "polar_bear": 1.19, "goat": 1.105,
        "fox": 0.4, "parrot": 0.54, "panda": 1.0625, "cat": 0.35, "ocelot": 0.595,
        "llama": 1.7765, "trader_llama": 1.7765}


def eyes_of(mob) -> float:
    return EYES.get(mob.mob_type, 1.74) * (0.535 if mob.baby else 1.0)


def sees(mob, target, server) -> bool:
    """LivingEntity.hasLineOfSight, to a player or a mob"""
    from .block_shapes import raycast
    if getattr(target, "mob_type", None) is not None:
        eyes = eyes_of(target)
    else:
        eyes = PLAYER_EYES - 0.35 if getattr(target, "sneaking", False) else PLAYER_EYES
    return raycast(server.get_block_at, (mob.x, mob.y + eyes_of(mob), mob.z),
                   (target.x, target.y + eyes, target.z)) is None


def find_target(mob, server):
    """NearestAttackableTargetGoal: a player it sees, until that one is out of reach or 60 ticks out of sight (300 if
    that player hit it)"""
    reach = float(mob.profile["follow_range"]) ** 2
    if mob.target_username is not None:
        for player in server.get_online_players():
            if (player.username == mob.target_username and _attackable(player) and mob.see_time > -mob.remembers
                    and mob.distance_squared_to(player.x, player.y, player.z) <= reach):
                return player
        mob.target_username = None
    if (mob.age_ticks + mob.entity_id) % 5:
        return None
    near = [(distance, k, p) for k, p in enumerate(server.get_online_players()) if _attackable(p)
            and (distance := mob.distance_squared_to(p.x, p.y, p.z)) <= reach]
    for _, _, player in sorted(near, key=lambda entry: entry[:2]):
        if sees(mob, player, server):
            mob.target_username, mob.see_time, mob.remembers = player.username, 0, FORGET_TICKS
            return player
    return None


def hurt(mob, attacker) -> None:
    """HurtByTargetGoal"""
    if attacker is not None and _attackable(attacker):
        mob.target_username, mob.see_time, mob.remembers = attacker.username, 0, FORGET_ATTACKER_TICKS


def goals(mob, server) -> bool:
    from .monsters import ZOMBIES
    from .pathfinding import walk
    target = find_target(mob, server)
    if mob.mob_type == "creeper" and (target is None or mob.distance_squared_to(target.x, target.y, target.z) >= 9.0):
        from .cat import nearest_cat
        from .fleeing import avoid
        speed = float(mob.profile["speed"])
        if avoid(mob, server, nearest_cat, speed, speed * 1.2 ** 2):
            mob.aggressive_ticks = max(0, mob.aggressive_ticks - 1)
            mob.target_x = mob.target_y = mob.target_z = None
            return True
    if target is None:
        mob.aggressive_ticks = max(0, mob.aggressive_ticks - 1)
        mob._tick_wander(server)
        return True
    if (mob.age_ticks + mob.entity_id) % 4 == 0:
        mob.see_time = max(mob.see_time, 0) + 4 if sees(mob, target, server) else min(mob.see_time, 0) - 4
    mob.target_x = mob.target_y = mob.target_z = None
    # only spiders (and wolves) go on to look for a way while they do not see it
    moving = walk(mob, server, target.x, target.y, target.z, float(mob.profile["speed"]),
                  may_plan=mob.see_time >= 0 or mob.mob_type == "spider")
    distance = mob.distance_squared_to(target.x, target.y, target.z)
    if not moving:
        mob._look_at(target.x, target.y + PLAYER_EYES - eyes_of(mob), target.z)
    if (mob.mob_type == "spider" and distance > 1.0
            and (mob.hit_wall if not mob.on_ground else not moving)):
        mob.nav.stop()
        mob.push_to(target.x, target.z)             # WallClimberNavigation: straight on, and up the wall
    if mob.mob_type == "creeper":
        mob.aggressive_ticks = 30 if distance < 16.0 else max(0, mob.aggressive_ticks - 1)
    else:
        mob.aggressive_ticks = 20 if mob.mob_type in ZOMBIES and 0 < mob.attack_cooldown < 10 \
            else min(20, mob.aggressive_ticks + 1)
    return True
