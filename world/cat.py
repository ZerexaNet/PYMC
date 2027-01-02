"""Cats and ocelots (vanilla 1.21.1 Cat, Ocelot).

What tame cats share with dogs (the owner, sitting, following) is in world/wolf.py. PyMC has no villages and no swamp
huts, so cats only come out of spawn eggs, and players do not lie in beds, so cats do not sleep on them or bring gifts.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from functools import cache

KINDS = ("cat", "ocelot")
# registration order = registry id: CatVariant.bootstrap
COATS = ("tabby", "black", "red", "siamese", "british_shorthair", "calico", "persian", "ragdoll", "white", "jellie",
         "all_black")
PREY = {"cat": "rabbit", "ocelot": "chicken"}       # and baby turtles
STANDS, CROUCHES, SPRINTS = range(3)
# the speed modifiers of the goals; they count twice (horse.factor)
CREEP, WALK, RUN = 0.6 ** 2, 0.8 ** 2, 1.33 ** 2
FEAR_RANGE = 16.0
BED, SEAT = "bed", "seat"
# MoveToBlockGoal.findNearestBlock: the heights in the order it looks at them. CatLieOnBedGoal begins with -2, which
# skips the level of the cat
LEVELS = {BED: (-3, 2, -4, 3, -5, 4, -6, 5, -7), SEAT: (-1, 0, -2)}
SPOT_SPEED = {BED: 1.1 ** 2, SEAT: WALK}
SPOT_RANGE, GIVE_UP = 8, 1200
EVENT_DISTRUST, EVENT_TRUST = 40, 41
STRAY_TICKS = 2400                                  # from then on a wild one far away disappears
_rng = random.Random()


@dataclass
class Cat:
    trusting: bool = False                          # ocelots
    gait: int = STANDS
    lying: bool = False
    used_to: object = None                          # a player whose movements do not scare it
    watched: tuple = ()                             # x, y, z, yaw, pitch of the player that tempts it
    leaping: bool = False
    spot: tuple | None = None                       # BED or SEAT, and the block
    tries: int = 0
    stay: int = 0
    wait: dict = field(default_factory=lambda: {BED: 0, SEAT: 0})


def tamed(mob) -> bool:
    return mob.tame or mob.cat.trusting


def may_vanish(mob) -> bool:
    """removeWhenFarAway"""
    return not tamed(mob) and mob.age_ticks > STRAY_TICKS


def finalize_spawn(mob, rng, server) -> None:
    """Cat.finalizeSpawn: the all black ones only at full moon"""
    from .monsters import moon_brightness
    if mob.mob_type == "cat":
        mob.coat = rng.choice(COATS if server is not None and moon_brightness(server) > 0.9 else COATS[:-1])


def own_data(mob) -> tuple:
    if mob.mob_type == "ocelot":
        return ((17, "bool", mob.cat.trusting),)
    return ((17, "byte", (1 if mob.sits else 0) | (4 if mob.tame else 0)), (18, "uuid", mob.owner),
            (19, "cat_variant", COATS.index(mob.coat)), (20, "bool", mob.cat.lying), (21, "bool", False),
            (22, "dye", mob.collar))


def _sound(mob, server, name: str, volume: float = 1.0) -> None:
    from .animals import _queue
    _queue(server, ("sound", mob, "entity.cat." + name, volume, 1.0))


def try_to_trust(mob, server) -> None:
    """Ocelot.mobInteract"""
    from .animals import _queue
    mob.cat.trusting = _rng.randrange(3) == 0
    if mob.cat.trusting:
        mob.flees_from = None
    _queue(server, ("status", mob, EVENT_TRUST if mob.cat.trusting else EVENT_DISTRUST))


def nearest_cat(mob, server):
    """What creepers run from"""
    from .fleeing import mobs_by_type, nearest_seen
    mobs = mobs_by_type(server)
    return next((found for kind in ("ocelot", "cat")
                 if (found := nearest_seen(mob, mobs.get(kind, ()), 6.0, server, 3.0)) is not None), None)


def sits_on_chest(server, x: int, y: int, z: int) -> bool:
    """ChestBlock.isCatSittingOnChest"""
    from .arrows import _overlap, box_of
    from .fleeing import mobs_by_type
    return any(mob.sits and _overlap(box_of(mob), (x, y + 1, z, x + 1, y + 2, z + 1))
               for mob in mobs_by_type(server).get("cat", ()))


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    from . import animals
    cat = mob.cat
    cat.gait = STANDS
    if mob.mob_type == "ocelot":
        mob.panic_ticks = 0                         # has no PanicGoal
    elif (mob.panic_ticks or mob.panic_to) and animals._panic(mob, server):
        mob.sits = False
        _leave(mob)
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    if mob.tame and mob.sitting and not mob.in_water and (mob.on_ground or mob.sits):
        _leave(mob)
        mob.sits = True
        mob.prey = None
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    if cat.spot is None:
        mob.sits = False
    _choose(mob, server)
    if _decide(mob, server):
        mob.target_x = mob.target_y = mob.target_z = None
        mob.look_time = 0
        return True
    mob._tick_passive_ai(server)
    return True


def _decide(mob, server) -> bool:
    from .animals import _breed
    from .wolf import _follow
    if mob.tame:
        if _use_spot(mob, server, BED):
            return True
        if _follow(mob, server, 5.0):
            _leave(mob)
            return True
        if _use_spot(mob, server, SEAT):
            return True
    elif _wary(mob, server):
        return True
    return _hunt(mob, server) or (mob.in_love > 0 and _breed(mob, server))


def _wary(mob, server) -> bool:
    """TemptGoal and AvoidEntityGoal"""
    from .fleeing import avoid
    fleeing = mob.flees_from is not None and mob.mob_type == "cat"      # both goals of a cat have the same priority
    if not fleeing and _tempted(mob, server):
        mob.flees_from = mob.flees_to = None
        return True
    if mob.cat.trusting:
        return False
    speed = float(mob.profile["speed"])
    if not avoid(mob, server, _player_near, speed * WALK, speed * RUN):
        return False
    enemy = mob.flees_from
    if enemy is not None and mob.distance_squared_to(enemy.x, enemy.y, enemy.z) < 49.0:
        mob.cat.gait = SPRINTS
    return True


def _player_near(mob, server):
    from .enderman import _attackable
    from .fleeing import nearest_seen
    near = [p for p in server.get_online_players() if _attackable(p) and mob.distance_squared_to(p.x, p.y, p.z)
            <= (FEAR_RANGE * (0.8 if getattr(p, "sneaking", False) else 1.0)) ** 2]
    return nearest_seen(mob, near, FEAR_RANGE, server, 3.0) if near else None


def _view(player) -> tuple:
    return player.x, player.y, player.z, getattr(player, "yaw", 0.0), getattr(player, "pitch", 0.0)


def _scared(mob, player) -> bool:
    """TemptGoal.canContinueToUse with canScare: the player moved or turned within 6 blocks"""
    now, before = _view(player), mob.cat.watched
    if mob.distance_squared_to(*now[:3]) < 36.0:
        turned = max(abs((now[3] - before[3] + 180.0) % 360.0 - 180.0), abs(now[4] - before[4]))
        if turned > 5.0 or sum((a - b) ** 2 for a, b in zip(now[:3], before[:3])) > 0.01:
            return True
        mob.cat.watched = before[:3] + now[3:]
    else:
        mob.cat.watched = now
    return False


def _tempted(mob, server) -> bool:
    from .animals import _tempt
    cat, player = mob.cat, mob.tempted
    half = (mob.age_ticks + mob.entity_id) % 2 == 0
    if player and half and not cat.trusting and player is not cat.used_to and _scared(mob, player):
        mob.tempted, mob.calm_down = False, 100
        mob.nav.stop()
        return False
    if not _tempt(mob, server):
        return False
    if mob.tempted is not player:
        cat.watched = _view(mob.tempted)
    cat.gait = CROUCHES
    if mob.mob_type == "cat":
        if half and cat.used_to is None and not _rng.randrange(300):
            cat.used_to = mob.tempted
        elif half and not _rng.randrange(250):
            cat.used_to = None
        if mob.age_ticks % 100 == 0:
            _sound(mob, server, "purreow")
    return True


# ---------------------------------------------------------------- the hunt

def _choose(mob, server) -> None:
    """NearestAttackableTargetGoal and NonTameRandomTargetGoal"""
    from .fleeing import mobs_by_type, nearest_seen
    from .wolf import HUNGRY, attack
    if mob.prey is not None or mob.tame or (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(5):
        return
    found = nearest_seen(mob, mobs_by_type(server).get(PREY[mob.mob_type], ()), float(mob.profile["follow_range"]), server)
    if found is not None:
        attack(mob, found, HUNGRY)


def _hunt(mob, server) -> bool:
    """LeapAtTargetGoal and OcelotAttackGoal"""
    from .animals import _queue
    from .pathfinding import walk
    from .wolf import HUNGRY, keeps_enemy
    cat, prey = mob.cat, mob.prey
    if cat.leaping:
        cat.leaping = not mob.on_ground
        if cat.leaping:
            return True
    if prey is None or not keeps_enemy(mob, server, {HUNGRY: 0} if mob.mob_type == "cat" else None):
        return False
    dx, dz = prey.x - mob.x, prey.z - mob.z
    distance = mob.distance_squared_to(prey.x, prey.y, prey.z)
    if mob.on_ground and 4.0 <= distance <= 16.0 and not _rng.randrange(6):
        flat = math.hypot(dx, dz)
        if flat > 1.0e-4:
            mob.vx, mob.vz = dx / flat * 0.4 + mob.vx * 0.2, dz / flat * 0.4 + mob.vz * 0.2
        mob.vy, mob.support, mob.nav.jumping = 0.3 + 0.08, None, False
        mob.on_ground, cat.leaping = False, True
        return True
    reach = 1.44                                    # twice its width, squared
    speed, cat.gait = (RUN, SPRINTS) if reach < distance < 16.0 else (CREEP, CROUCHES) if distance < 225.0 else (WALK, STANDS)
    if not walk(mob, server, prey.x, prey.y, prey.z, float(mob.profile["speed"]) * speed):
        mob._look_at(prey.x, prey.y, prey.z)
    if distance <= reach and mob.attack_cooldown <= 0:
        mob.attack_cooldown = 20
        _queue(server, ("bite", mob, prey))
    return True


# ---------------------------------------------------------------- beds, chests and furnaces

@cache
def _spots() -> tuple[frozenset, frozenset, frozenset]:
    """States of beds, of what it sits on (lit furnaces, the feet of beds), and of chests"""
    from .chunk_io import STATE_ID_TO_BLOCK
    beds, seats, chests = set(), set(), set()
    for state, (name, props) in STATE_ID_TO_BLOCK.items():
        if name.endswith("_bed"):
            beds.add(state)
            if props.get("part") != "head":
                seats.add(state)
        elif name == "minecraft:furnace" and props.get("lit") == "true":
            seats.add(state)
        elif name == "minecraft:chest":
            chests.add(state)
    return frozenset(beds), frozenset(seats), frozenset(chests)


def _is_bed(server, x: int, y: int, z: int) -> bool:
    return server.get_block_at(x, y, z) in _spots()[0] and not server.get_block_at(x, y + 1, z)


def _is_seat(server, x: int, y: int, z: int) -> bool:
    state = server.get_block_at(x, y, z)
    _, seats, chests = _spots()
    if state not in seats and state not in chests or server.get_block_at(x, y + 1, z):
        return False
    if state in chests:
        from .block_behavior import container_manager
        container = container_manager.get_container(x, y, z)
        return container is None or not container.viewers
    return True


_FITS = {BED: _is_bed, SEAT: _is_seat}


def _leave(mob) -> None:
    cat = mob.cat
    if cat.spot is not None:
        if cat.spot[0] == SEAT:
            mob.sits = False
        cat.spot, cat.lying = None, False
        mob.nav.stop()


def _use_spot(mob, server, kind: str) -> bool:
    """CatLieOnBedGoal and CatSitOnBlockGoal"""
    from .pathfinding import walk
    from .rabbit import find_block
    cat = mob.cat
    if cat.spot is not None and cat.spot[0] == kind:
        if not (-cat.stay <= cat.tries <= GIVE_UP and _FITS[kind](server, *cat.spot[1])):
            _leave(mob)
            return False
    else:
        if (mob.age_ticks + mob.entity_id) % 2:
            return False
        if cat.wait[kind] > 0:
            cat.wait[kind] -= 1
            return False
        cat.wait[kind] = 40 if kind == BED else 100 + _rng.randrange(100)
        found = find_block(mob, server, SPOT_RANGE, _FITS[kind], LEVELS[kind])
        if found is None:
            return False
        _leave(mob)
        mob.nav.stop()
        cat.spot, cat.tries = (kind, found), 0
        cat.stay = _rng.randrange(_rng.randrange(GIVE_UP) + GIVE_UP) + GIVE_UP
    x, y, z = cat.spot[1]
    there = mob.distance_squared_to(x + 0.5, y + 1.5, z + 0.5) < 1.0
    if there:
        cat.tries -= 1
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
    else:
        cat.tries += 1
        walk(mob, server, x + 0.5, y + 1.0, z + 0.5, float(mob.profile["speed"]) * SPOT_SPEED[kind])
    if kind == BED:
        cat.lying = there
        if there and mob.age_ticks % 5 == 0:
            _sound(mob, server, "purr", 0.6 + 0.4 * (_rng.random() - _rng.random()))
    else:
        mob.sits = there
    return True
