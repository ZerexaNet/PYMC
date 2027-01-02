"""Wolves: packs that hunt, and dogs that follow, sit and fight for their owner (vanilla 1.21.1 Wolf, TamableAnimal)."""

from __future__ import annotations

import math
import random
import uuid

from .hunting import FORGET_ATTACKER_TICKS, FORGET_TICKS, sees

# world/biomes: WolfVariants.bootstrap
_COATS = {"taiga": "pale", "snowy_taiga": "ashen", "old_growth_pine_taiga": "black",
          "old_growth_spruce_taiga": "chestnut", "grove": "snowy", "forest": "woods",
          **dict.fromkeys(("bamboo_jungle", "jungle", "sparse_jungle"), "rusty"),
          **dict.fromkeys(("savanna", "savanna_plateau", "windswept_savanna"), "spotted"),
          **dict.fromkeys(("badlands", "eroded_badlands", "wooded_badlands"), "striped")}
COATS = frozenset(_COATS.values())
PREY = ("sheep", "rabbit", "fox")                   # and baby turtles
SKELETONS = ("skeleton", "stray", "bogged")
TAME_HEALTH, WILD_HEALTH = 40.0, 8.0
EVENT_SMOKE, EVENT_HEARTS, EVENT_SHAKE = 6, 7, 8
# why it fights, the more important first
OWNER_HURT, OWNER_FIGHTS, HURT, ANGRY, HUNGRY, BONES = range(1, 7)
_rng = random.Random()


def is_player(entity) -> bool:
    return hasattr(entity, "inventory_obj")


def _uuid(entity) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(entity.uuid)) if is_player(entity) else entity.uuid_value
    except ValueError:
        return None


def coat_of_biome(mob, server) -> str:
    """WolfVariants.getSpawnVariant"""
    from .advancement_triggers import biome_at
    at = tuple(math.floor(v) for v in (mob.x, mob.y, mob.z))
    biome = biome_at(server, *at) if getattr(server, "world_storage", None) is not None else None
    return _COATS.get((biome or "").removeprefix("minecraft:"), "pale")


# ---------------------------------------------------------------- the owner

def owner_of(mob, server):
    """The owner, when that player is online"""
    if mob.owner is None:
        return None
    return next((p for p in server.get_online_players() if _uuid(p) == mob.owner), None)


def is_owner(mob, entity) -> bool:
    return mob.owner is not None and _uuid(entity) == mob.owner


def tame(mob, player, server) -> None:
    """TamableAnimal.tame"""
    mob.tame, mob.owner = True, _uuid(player)
    if mob.mob_type == "wolf":
        mob.attributes.set_base("generic.max_health", TAME_HEALTH)
        mob.set_health(TAME_HEALTH)
    from .advancement_triggers import fire
    fire(player, "tame_animal", server, entity=mob)


def try_to_tame(mob, player, server) -> None:
    from .animals import _queue
    if _rng.randrange(3):
        _queue(server, ("status", mob, EVENT_SMOKE))
        return
    tame(mob, player, server)
    _forget(mob)
    mob.sitting = True
    _queue(server, ("status", mob, EVENT_HEARTS))


def toggle_sitting(mob) -> None:
    mob.sitting = not mob.sitting
    _forget(mob)
    mob.vx = mob.vz = 0.0


def can_mate(mob, other) -> bool:
    return mob.tame and other.tame and not (other.sits and mob.mob_type == "wolf")


def owner_hurt(server, player, attacker) -> None:
    """OwnerHurtByTargetGoal: somebody hit this player"""
    _call_dogs(server, player, attacker, OWNER_HURT)
    if attacker is not None and attacker is not player:
        from .fox import friend_hurt
        friend_hurt(server, player, attacker)


def owner_fights(server, player, target) -> None:
    """OwnerHurtTargetGoal: this player hit somebody"""
    _call_dogs(server, player, target, OWNER_FIGHTS)


def _call_dogs(server, player, enemy, why: int) -> None:
    from .fleeing import mobs_by_type
    if enemy is None or enemy is player:
        return
    for mob in mobs_by_type(server).get("wolf", ()):
        if (mob.tame and not mob.sitting and is_owner(mob, player) and why < mob.prey_why
                and may_attack(mob, enemy, server) and _wants(mob, enemy, server)):
            attack(mob, enemy, why)


def _wants(mob, enemy, server) -> bool:
    """Wolf.wantsToAttack"""
    if is_player(enemy):
        return bool((getattr(server, "config", None) or {}).get("pvp", True))
    return enemy.mob_type != "creeper" and not enemy.tame


# ---------------------------------------------------------------- whom it fights

def may_attack(mob, enemy, server) -> bool:
    """Still there, and within reach of TargetGoal"""
    if is_player(enemy):
        from .enderman import _attackable
        if not _attackable(enemy) or (mob.llama is None and is_owner(mob, enemy)) or enemy not in server.get_online_players():
            return False
    elif not enemy.alive or enemy.health <= 0 or server.entity_manager.get_entity(enemy.entity_id) is not enemy:
        return False
    return enemy is not mob and mob.distance_squared_to(enemy.x, enemy.y, enemy.z) <= float(mob.profile["follow_range"]) ** 2


def attack(mob, enemy, why: int) -> None:
    mob.prey, mob.prey_why, mob.see_time = enemy, why, 0
    mob.nav.stop()


def _forget(mob) -> None:
    mob.prey, mob.prey_why, mob.follows = None, 99, False
    mob.nav.stop()


def _calm(mob) -> None:
    """NeutralMob.stopBeingAngry"""
    mob.anger_ticks, mob.angry_at = 0, None
    _forget(mob)


def hurt(mob, server, attacker) -> None:
    """Wolf.hurt"""
    mob.sitting = False
    if attacker is None:
        mob.panic_ticks = 40                        # only fire and the like: it does not run from a fight
        return
    fight_back(mob, server, attacker, lambda other: other.owner == mob.owner)


def fight_back(mob, server, attacker, helps) -> None:
    """HurtByTargetGoal with alertOthers: babies (but wolves and pandas) only call the ones that help"""
    from .fleeing import mobs_by_type
    if not may_attack(mob, attacker, server):
        return
    if HURT < mob.prey_why and (mob.age >= 0 or mob.mob_type in ("wolf", "panda")):
        attack(mob, attacker, HURT)
    reach = float(mob.profile["follow_range"])
    for other in mobs_by_type(server).get(mob.mob_type, ()):
        if (other is not mob and other.prey is None and helps(other) and abs(other.x - mob.x) <= reach
                and abs(other.z - mob.z) <= reach and abs(other.y - mob.y) <= 10.0
                and may_attack(other, attacker, server)):
            attack(other, attacker, HURT)


def find_angry_at(mob, server) -> None:
    """NearestAttackableTargetGoal with NeutralMob.isAngryAt"""
    if mob.prey_why <= ANGRY or mob.anger_ticks <= 0 or mob.angry_at is None or _rng.randrange(5):
        return
    for player in server.get_online_players():
        if _uuid(player) == mob.angry_at and may_attack(mob, player, server) and sees(mob, player, server):
            attack(mob, player, ANGRY)
            return


def _choose(mob, server) -> None:
    """NearestAttackableTargetGoal for players it is angry at, prey and skeletons"""
    from .fleeing import mobs_by_type, nearest_seen
    if (mob.age_ticks + mob.entity_id) % 2:
        return
    reach = float(mob.profile["follow_range"])
    find_angry_at(mob, server)
    for why, kinds in ((HUNGRY, () if mob.tame else PREY), (BONES, SKELETONS)):
        if mob.prey is not None or not kinds or _rng.randrange(5):
            continue
        mobs = mobs_by_type(server)
        found = nearest_seen(mob, [m for kind in kinds for m in mobs.get(kind, ())], reach, server)
        if found is not None:
            attack(mob, found, why)


def update_anger(mob, server) -> None:
    """NeutralMob.updatePersistentAnger; it forgives the dead"""
    enemy = mob.prey
    if enemy is not None and (enemy.health <= 0 or getattr(enemy, "_dead", False)):
        _calm(mob)
        return
    if enemy is not None and _uuid(enemy) != mob.angry_at:
        mob.angry_at, mob.anger_ticks = _uuid(enemy), _rng.randint(400, 780)
    if mob.anger_ticks > 0 and (enemy is None or not is_player(enemy)):
        mob.anger_ticks -= 1
        if mob.anger_ticks == 0:
            _calm(mob)


def keeps_enemy(mob, server, patience: dict | None = None, reach: dict | None = None) -> bool:
    """TargetGoal.canContinueToUse: otherwise it forgets the enemy. ``patience`` (ticks out of sight) and ``reach``
    (blocks) are for the reasons that differ."""
    enemy = mob.prey
    if (mob.age_ticks + mob.entity_id) % 4 == 0:
        mob.see_time = 0 if sees(mob, enemy, server) else mob.see_time - 4
    unseen = ({HURT: FORGET_ATTACKER_TICKS, ANGRY: FORGET_TICKS} | (patience or {})).get(mob.prey_why, math.inf)
    if (may_attack(mob, enemy, server) and -mob.see_time <= unseen
            and mob.distance_squared_to(enemy.x, enemy.y, enemy.z) <= (reach or {}).get(mob.prey_why, math.inf) ** 2):
        return True
    _forget(mob)
    return False


def can_reach(mob, enemy, server) -> bool:
    """Mob.isWithinMeleeAttackRange, and it sees it"""
    from .arrows import _overlap, box_of
    x0, y0, z0, x1, y1, z1 = box_of(mob)
    return (_overlap((x0 - 0.83, y0, z0 - 0.83, x1 + 0.83, y1, z1 + 0.83), box_of(enemy))
            and sees(mob, enemy, server))


def _fight(mob, server) -> bool:
    """MeleeAttackGoal and LeapAtTargetGoal"""
    from .pathfinding import walk
    enemy = mob.prey
    if enemy is None or not keeps_enemy(mob, server):
        return False
    dx, dz = enemy.x - mob.x, enemy.z - mob.z
    distance = mob.distance_squared_to(enemy.x, enemy.y, enemy.z)
    if mob.on_ground and 4.0 <= distance <= 16.0 and not _rng.randrange(6):
        flat = math.hypot(dx, dz)
        if flat > 1.0e-4:
            mob.vx, mob.vz = dx / flat * 0.4 + mob.vx * 0.2, dz / flat * 0.4 + mob.vz * 0.2
        mob.vy, mob.support, mob.nav.jumping = 0.4 + 0.08, None, False
        mob.on_ground = False
    elif not walk(mob, server, enemy.x, enemy.y, enemy.z, float(mob.profile["speed"])):
        mob._look_at(enemy.x, enemy.y, enemy.z)
    if mob.attack_cooldown <= 0 and can_reach(mob, enemy, server):
        from .animals import _queue
        mob.attack_cooldown = 20
        _queue(server, ("bite", mob, enemy))
    return True


async def bite(mob, enemy, server) -> None:
    """Mob.doHurtTarget"""
    damage = float(mob.profile["attack_damage"])
    if is_player(enemy):
        from handlers.play.join import _damage_player
        before = enemy.health + getattr(enemy, "absorption", 0.0)
        await _damage_player(enemy, damage, mob.mob_type, server)
        if enemy.health + getattr(enemy, "absorption", 0.0) < before:
            owner_hurt(server, enemy, mob)
            if enemy.health <= 0:
                from .advancement_triggers import fire
                fire(enemy, "entity_killed_player", server, entity=mob)
        return
    from handlers.play.combat import _broadcast_entity_hurt, damage_mob
    before = enemy.health + enemy.absorption
    killed = damage_mob(server, enemy, damage, source=mob, damage_type="minecraft:mob_attack")
    if not killed and enemy.health + enemy.absorption >= before:
        return
    await _broadcast_entity_hurt(server, enemy.entity_id, enemy.x, enemy.z, attacker=mob,
                                 damage_type="minecraft:mob_attack", dead=killed)
    flat = math.hypot(enemy.x - mob.x, enemy.z - mob.z)
    if not killed and flat > 1.0e-4:
        enemy.vx, enemy.vz = (enemy.x - mob.x) / flat * 0.4, (enemy.z - mob.z) / flat * 0.4
        enemy.vy, enemy.on_ground, enemy.support = 0.36, False, None


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    from . import animals
    update_anger(mob, server)
    _shake(mob, server)
    mob.sits = bool(mob.tame and mob.sitting and not mob.in_water and (mob.on_ground or mob.sits))
    if mob.sits:
        if mob.prey is not None:
            _forget(mob)
        mob.vx = mob.vz = 0.0
        mob.target_x = mob.target_y = mob.target_z = None
        _beg(mob, server)
        return True
    mob.interested = False
    if (mob.panic_ticks or mob.panic_to) and animals._panic(mob, server):
        return True
    if not mob.tame and _avoid_llamas(mob, server):
        _forget(mob)
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    _choose(mob, server)
    if _fight(mob, server) or _follow(mob, server) or (mob.in_love > 0 and animals._breed(mob, server)):
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    if mob.target_x is None and _beg(mob, server):
        mob.vx *= 0.75
        mob.vz *= 0.75
        return True
    mob._tick_passive_ai(server)
    return True


def _avoid_llamas(mob, server) -> bool:
    """WolfAvoidEntityGoal: the stronger the llama, the more often"""
    from .fleeing import avoid
    from .horse import factor
    speed = float(mob.profile["speed"]) * factor(1.5)
    return avoid(mob, server, _strong_llama, speed, speed)


def _strong_llama(mob, server):
    from .fleeing import mobs_by_type, nearest_seen
    from .llama import KINDS
    mobs = mobs_by_type(server)
    llamas = [other for kind in KINDS for other in mobs.get(kind, ())]
    found = nearest_seen(mob, llamas, 24.0, server, 3.0) if llamas else None
    return found if found is not None and found.llama.strength >= _rng.randrange(5) else None


def _beg(mob, server) -> bool:
    """BegGoal: looks at somebody with a bone or meat"""
    from .animals import _tempting_players, item_tag
    food = item_tag("wolf_food") | {"minecraft:bone"}
    near = [(mob.distance_squared_to(p.x, p.y, p.z), k, p) for k, (p, items) in enumerate(_tempting_players(server))
            if not items.isdisjoint(food)]
    mob.interested = bool(near) and min(near)[0] <= 64.0
    if mob.interested:
        player = min(near)[2]
        mob._look_at(player.x, player.y + 1.62 - mob.profile["height"] * 0.8, player.z)
    return mob.interested


def _shake(mob, server) -> None:
    """Wolf.aiStep: shakes the water off once it stands on land"""
    from .animals import _queue
    if mob.in_water:
        mob.wet = True
    elif mob.wet and mob.on_ground and mob.nav.done:
        mob.wet = False
        _queue(server, ("status", mob, EVENT_SHAKE))
        _queue(server, ("sound", mob, "entity.wolf.shake", 0.4, (_rng.random() - _rng.random()) * 0.2 + 1.0))


def _follow(mob, server, stop: float = 2.0, start: float = 10.0) -> bool:
    """FollowOwnerGoal: from ``start`` blocks away up to ``stop``; from 12 on it appears beside the owner"""
    from .pathfinding import walk
    owner = owner_of(mob, server) if mob.tame and not mob.sitting else None
    if owner is None or owner.gamemode == "spectator" or getattr(owner, "_dead", False):
        mob.follows = False
        return False
    distance = mob.distance_squared_to(owner.x, owner.y, owner.z)
    if not mob.follows:
        if distance < start * start:
            return False
        mob.follows = True
        mob.nav.stop()
    elif distance <= stop * stop:
        mob.follows = False
        mob.nav.stop()
        return False
    if distance >= 144.0:
        if (mob.age_ticks + mob.entity_id) % 10 == 0:
            _appear_beside(mob, owner, server)
        mob.vx = mob.vz = 0.0
        return True
    if not walk(mob, server, owner.x, owner.y, owner.z, float(mob.profile["speed"])) and distance < start * start:
        mob.follows = mob.nav.search is not None
    return True


def _appear_beside(mob, owner, server) -> bool:
    """TamableAnimal.teleportToAroundBlockPos"""
    from .animals import _queue
    from .mob_physics import collisions, width_of
    from .pathfinding import WALKABLE, view_of
    from .random_ticks import _name_props
    view, half = view_of(server), width_of(mob) / 2
    for _ in range(10):
        dx, dz, dy = _rng.randint(-3, 3), _rng.randint(-3, 3), _rng.randint(-1, 1)
        if abs(dx) < 2 and abs(dz) < 2:
            continue
        x, y, z = math.floor(owner.x) + dx, math.floor(owner.y) + dy, math.floor(owner.z) + dz
        if view.walk(x, y, z) != WALKABLE or (
                mob.flight is None and _name_props(server.get_block_at(x, y - 1, z))[0].endswith("leaves")):
            continue
        if collisions(server, x + 0.5 - half, y, z + 0.5 - half, x + 0.5 + half, y + mob.profile["height"], z + 0.5 + half):
            continue
        mob.x, mob.y, mob.z = x + 0.5, float(y), z + 0.5
        mob.vx = mob.vy = mob.vz = 0.0
        mob.nav.stop()
        _queue(server, ("moved", mob))
        return True
    return False
