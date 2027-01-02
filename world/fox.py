"""Foxes: they sleep in the shade by day, creep up on chickens and rabbits, carry things in their mouth and defend the
players that bred them (vanilla 1.21.1 Fox)."""

from __future__ import annotations

import math
import random

from . import rabbit, wolf
from .mob_equipment import MAIN, item, set_item

COATS = {"red": 0, "snow": 1}
STALKED = ("chicken", "rabbit")                     # and fish, baby turtles
DEFEND = wolf.OWNER_HURT                            # why it fights: the order in world/wolf.py
EVENT_EAT = 45
# speed modifiers count twice: world/horse.py
STALK, MELEE, SHELTER, TO_FOOD, AVOID, AVOID_NEAR = (m * m for m in (1.5, 1.2, 1.25, 1.2, 1.6, 1.4))
CROUCH_TICKS, STUCK_TICKS, SLEEP_WAIT, EATS_AFTER = 15, 40, 140, 600
_SITTING, _CROUCHING, _INTERESTED, _POUNCING, _SLEEPING, _STUCK, _DEFENDING = 1, 4, 8, 16, 32, 64, 128
_rng = random.Random()


class Fox:
    """What only foxes have: MobEntity.fox"""
    __slots__ = ("trusted", "sitting", "sleeping", "defending", "crouching", "interested", "pouncing", "stuck", "eaten",
                 "doing", "way", "sleep_wait", "shelter_wait", "looks", "look_ticks", "look", "bush", "bush_wait",
                 "bush_ticks", "picking", "wants")

    def __init__(self):
        self.trusted: list = []                     # up to two UUIDs
        self.sitting = self.sleeping = self.defending = self.interested = self.pouncing = False
        self.crouching = self.stuck = self.eaten = 0                    # ticks; stuck: head first in the snow
        self.doing = self.way = None                # the goal that uses the navigation, and where to
        self.sleep_wait, self.shelter_wait = _rng.randrange(SLEEP_WAIT), 100
        self.looks, self.look_ticks, self.look = 0, 0, (0.0, 1.0)
        self.bush, self.bush_wait, self.bush_ticks, self.picking = None, _rng.randrange(400), 0, 0
        self.wants = None                           # the item it runs to

    def rest(self) -> None:
        self.sitting = self.sleeping = self.interested = False
        self.crouching = 0


def _block(mob) -> tuple[int, int, int]:
    return math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)


def _sound(mob, server, name: str) -> None:
    from .animals import _queue
    _queue(server, ("sound", mob, "entity.fox." + name, 1.0, 1.0))


# ---------------------------------------------------------------- birth and trust

def finalize_spawn(mob, rng, group: dict, server) -> None:
    from .advancement_triggers import biome_at
    from .inventory import ItemStack
    if "coat" not in group:
        biome = biome_at(server, *_block(mob)) if getattr(server, "world_storage", None) is not None else None
        group["coat"] = "snow" if (biome or "").removeprefix("minecraft:") in rabbit.SNOWY else "red"
    mob.coat = group["coat"]
    if rng.random() < 0.2:
        roll = rng.random()
        name = ("emerald" if roll < 0.05 else "egg" if roll < 0.2
                else rng.choice(("rabbit_foot", "rabbit_hide")) if roll < 0.4
                else "wheat" if roll < 0.6 else "leather" if roll < 0.8 else "feather")
        set_item(mob, MAIN, ItemStack("minecraft:" + name, 1))


def trust(mob, who) -> None:
    """Fox.addTrustedUUID"""
    if who is not None and who not in mob.fox.trusted:
        mob.fox.trusted = [*mob.fox.trusted[:1], who]


def trust_breeders(child, mob, partner) -> None:
    for parent in (mob, partner):
        trust(child, parent.love_cause)


def friend_hurt(server, player, attacker) -> None:
    """DefendTrustedTargetGoal: somebody hit this player"""
    from .fleeing import mobs_by_type
    from .hunting import sees
    who = wolf._uuid(player)
    for mob in mobs_by_type(server).get("fox", ()):
        fox = mob.fox
        if (who in fox.trusted and mob.prey_why > DEFEND and wolf._uuid(attacker) not in fox.trusted
                and wolf.may_attack(mob, attacker, server) and sees(mob, attacker, server)):
            wolf.attack(mob, attacker, DEFEND)
            fox.rest()
            fox.defending = True
            _sound(mob, server, "aggro")


# ---------------------------------------------------------------- what it holds

def drop_held(mob, server) -> None:
    """Fox.dropAllDeathLoot: always, and before the experience is counted"""
    held = item(mob, MAIN)
    if held is not None:
        set_item(mob, MAIN, None)
        _put(mob, server, held, 10)


def _put(mob, server, stack, delay: int, ahead: float = 0.0, up: float = 0.0) -> None:
    from .animals import _announce
    yaw = math.radians(mob.yaw)
    entity = server.entity_manager.create_item(mob.x - math.sin(yaw) * ahead, mob.y + up, mob.z + math.cos(yaw) * ahead,
                                               stack.item_id, stack.count, stack)
    entity.pickup_delay = delay
    _announce(server, entity)


def _can_hold(mob, stack) -> bool:
    from .food import food_of
    held = item(mob, MAIN)
    return held is None or (mob.fox.eaten > 0 and food_of(stack.item_id) is not None and food_of(held.item_id) is None)


def _items_near(mob, server):
    """The items around that can be picked up, sorted into squares of 16 blocks once per tick"""
    manager = server.entity_manager
    cached = getattr(manager, "items_by_square", None)
    if cached is None or cached[0] != manager.tick_stamp:
        cached = manager.items_by_square = manager.tick_stamp, {}
        for entity in manager.of_kind("item"):
            if entity.pickup_delay <= 0:
                cached[1].setdefault((int(entity.x // 16), int(entity.z // 16)), []).append(entity)
    squares = cached[1]
    if squares:
        for x in range(int((mob.x - 9) // 16), int((mob.x + 9) // 16) + 1):
            for z in range(int((mob.z - 9) // 16), int((mob.z + 9) // 16) + 1):
                for entity in squares.get((x, z), ()):
                    if entity.alive and manager.get_entity(entity.entity_id) is entity:
                        yield entity


def _within(mob, entity, flat: float, down: float, up: float) -> bool:
    return (abs(entity.x - mob.x) <= flat and abs(entity.z - mob.z) <= flat
            and -down <= entity.y - mob.y <= mob.profile["height"] + up)


def _take(mob, server) -> None:
    """Mob.aiStep and Fox.pickUpItem"""
    from .animals import _queue
    if not (getattr(server, "gamerules", None) or {}).get("mobGriefing", True):
        return
    for entity in _items_near(mob, server):
        if not _within(mob, entity, 1.425, 0.25, 0.0):
            continue
        stack = entity.item_stack()
        if not _can_hold(mob, stack):
            continue
        server.entity_manager.remove_entity(entity.entity_id)
        _queue(server, ("fox", mob, "taken", entity.entity_id))
        if stack.count > 1:
            rest = stack.copy()
            rest.count = stack.count - 1
            _put(mob, server, rest, 0)
        held = item(mob, MAIN)
        if held is not None:
            _put(mob, server, held, 40, 1.0, 1.0)
            _sound(mob, server, "spit")
        stack.count = 1
        set_item(mob, MAIN, stack)
        mob.drop_chances[MAIN] = 2.0
        mob.fox.eaten = 0


def _eat(mob, server) -> None:
    """The first part of Fox.aiStep: half a minute after it got the food"""
    from .animals import _queue
    from .food import food_of
    fox, held = mob.fox, item(mob, MAIN)
    fox.eaten += 1
    food = food_of(held.item_id) if held is not None else None
    if food is None or mob.prey is not None or not mob.on_ground or fox.sleeping:
        return
    if fox.eaten > EATS_AFTER:
        from handlers.play.effects import container_of
        from .effects import EffectInstance
        from .inventory import ItemStack
        for effect in food.get("effects", ()):
            if _rng.random() < effect["probability"]:
                container_of(mob).add(EffectInstance(effect["id"], effect["amplifier"], effect["duration"]), target=mob)
        set_item(mob, MAIN, ItemStack("minecraft:glass_bottle", 1) if held.item_id == "minecraft:honey_bottle" else None)
        fox.eaten = 0
    elif fox.eaten > EATS_AFTER - 40 and _rng.random() < 0.1:
        _sound(mob, server, "eat")
        _queue(server, ("status", mob, EVENT_EAT))


# ---------------------------------------------------------------- where it is

def _is_day(server) -> bool:
    from .daylight_detector import _weather, sky_darken
    return sky_darken(int(getattr(server, "world_time", 0)), *_weather(server)) < 4


def _open_sky(server, x: int, y: int, z: int) -> bool:
    from .monsters import sees_sky
    return getattr(server, "world_storage", None) is not None and sees_sky(server, x, y, z)


def _dark(server, x: int, y: int, z: int) -> bool:
    """Animal.getWalkTargetValue below 0"""
    from .blocks import GRASS_BLOCK
    from .daylight_detector import _weather, sky_darken
    from .spawning import _light_at
    if server.get_block_at(x, y - 1, z) == GRASS_BLOCK or getattr(server, "world_storage", None) is None:
        return False
    light = _light_at(server, x, y, z, server.entity_manager.tick_stamp) if -64 <= y < 320 else None
    if light is None:
        return True
    return max(light[0], light[1] - sky_darken(int(getattr(server, "world_time", 0)), *_weather(server))) < 12


def _sheltered(mob, server) -> bool:
    x, _, z = _block(mob)
    y = math.floor(mob.y + mob.profile["height"])
    return not _open_sky(server, x, y, z) and not _dark(server, x, y, z)


def _alarmed(mob, server) -> bool:
    """FoxAlertableEntitiesSelector: anybody within 12 blocks, but foxes, tame animals and friends"""
    from .enderman import _attackable
    from .fleeing import mobs_by_type
    for player in server.get_online_players():
        if (abs(player.y - mob.y) <= 7.0 and mob.distance_squared_to(player.x, player.y, player.z) <= 144.0
                and _attackable(player) and not getattr(player, "sneaking", False)
                and wolf._uuid(player) not in mob.fox.trusted):
            return True
    return any(abs(other.x - mob.x) <= 12.0 and abs(other.y - mob.y) <= 7.0 and not other.tame and not other.invulnerable
               and mob.distance_squared_to(other.x, other.y, other.z) <= 144.0
               for kind, others in mobs_by_type(server).items() if kind != "fox" for other in others)


def _enemy(mob, server):
    """AvoidEntityGoal for players, wolves and polar bears"""
    from .enderman import _attackable
    from .fleeing import mobs_by_type, nearest_seen
    mobs = mobs_by_type(server)
    return (nearest_seen(mob, [p for p in server.get_online_players() if _attackable(p) and not getattr(p, "sneaking", False)
                               and wolf._uuid(p) not in mob.fox.trusted], 16.0, server, 3.0)
            or nearest_seen(mob, [w for w in mobs.get("wolf", ()) if not w.tame], 8.0, server, 3.0)
            or nearest_seen(mob, mobs.get("polar_bear", ()), 8.0, server, 3.0))


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    fox = mob.fox
    _eat(mob, server)
    _take(mob, server)
    if fox.stuck > 0:                               # FaceplantGoal
        fox.stuck -= 1
        mob.vx = mob.vz = 0.0
        if _rng.random() < 0.2:
            from .animals import _queue
            _queue(server, ("fox", mob, "crumbs", _block(mob)))
        return True
    _choose(mob, server)
    if mob.in_water or mob.prey is not None or getattr(server, "weather", "clear") == "thunder":
        fox.sleeping = False
    if mob.in_water or fox.sleeping:
        fox.sitting = False
    if mob.prey is None:
        fox.interested, fox.crouching, fox.defending = False, 0, False
    elif fox.defending and _rng.random() < 0.05:
        _sound(mob, server, "aggro")
    if fox.pouncing and _pounce(mob, server):
        return True
    if _decide(mob, server, fox):
        mob.target_x = mob.target_y = mob.target_z = None
        mob.look_time = 0
        return True
    fox.doing = None
    mob._tick_passive_ai(server)
    return True


def _begin(mob, what: str) -> None:
    fox = mob.fox
    if fox.doing != what:
        fox.rest()
        fox.doing, fox.way = what, None
        mob.nav.stop()


def _decide(mob, server, fox) -> bool:
    from . import animals
    from .fleeing import avoid
    speed = float(mob.profile["speed"])
    if not fox.defending and (mob.panic_ticks or mob.panic_to):
        _begin(mob, "panic")
        if animals._panic(mob, server):
            return True
    if mob.in_love > 0 and animals._breed(mob, server):
        fox.rest()
        fox.doing = "breed"
        return True
    if not fox.defending and avoid(mob, server, _enemy, speed * AVOID, speed * AVOID_NEAR):
        fox.rest()
        fox.doing = "avoid"
        return True
    if mob.prey is not None:
        return _hunt(mob, server, speed)
    if _seek_shelter(mob, server, speed) or _sleep(mob, server):
        return True
    if mob.age < 0 and animals._follow_parent(mob, server):
        fox.rest()
        fox.doing = "follow"
        return True
    return _pick_berries(mob, server, speed) or _fetch(mob, server, speed) or _sit(mob, server)


def _go(mob, server, speed: float) -> bool:
    """One tick on the way to ``fox.way``, which does not move. False: it is as near as it gets"""
    from .pathfinding import follow, plan
    fox = mob.fox
    if fox.way is not None:
        if plan(mob, server, *fox.way) is None:
            return True
        fox.way = None
    return follow(mob, speed)


# ---------------------------------------------------------------- hunting

def _choose(mob, server) -> None:
    """NearestAttackableTargetGoal for chickens and rabbits"""
    from .fleeing import mobs_by_type, nearest_seen
    if mob.prey is not None and not wolf.keeps_enemy(mob, server):
        mob.fox.defending = False
    if mob.prey is not None or (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(5):
        return
    mobs = mobs_by_type(server)
    found = nearest_seen(mob, [other for kind in STALKED for other in mobs.get(kind, ())],
                         float(mob.profile["follow_range"]), server)
    if found is not None:
        wolf.attack(mob, found, wolf.HUNGRY)


def _hunt(mob, server, speed: float) -> bool:
    """StalkPreyGoal, the start of FoxPounceGoal, and FoxMeleeAttackGoal"""
    from .animals import _queue
    from .pathfinding import walk
    fox, enemy = mob.fox, mob.prey
    distance = mob.distance_squared_to(enemy.x, enemy.y, enemy.z)
    if fox.crouching:
        fox.crouching += 1
        mob.vx = mob.vz = 0.0
        mob._look_at(enemy.x, enemy.y, enemy.z)
        if fox.crouching <= CROUCH_TICKS:
            return True
        if _way_is_clear(mob, enemy, server):
            _start_pounce(mob, enemy)
            return True
        fox.crouching, fox.interested = 0, False
    elif distance > 36.0 and getattr(enemy, "mob_type", None) in STALKED:
        _begin(mob, "stalk")
        if not walk(mob, server, enemy.x, enemy.y, enemy.z, speed * STALK):
            mob._look_at(enemy.x, enemy.y, enemy.z)
        return True
    elif fox.doing == "stalk" and _way_is_clear(mob, enemy, server):
        mob.nav.stop()
        fox.doing, fox.crouching, fox.interested = "crouch", 1, True
        mob.vx = mob.vz = 0.0
        return True
    _begin(mob, "melee")
    if not walk(mob, server, enemy.x, enemy.y, enemy.z, speed * MELEE):
        mob._look_at(enemy.x, enemy.y, enemy.z)
    if mob.attack_cooldown <= 0 and wolf.can_reach(mob, enemy, server):
        mob.attack_cooldown = 20
        _queue(server, ("bite", mob, enemy))
        _sound(mob, server, "bite")
    return True


def _way_is_clear(mob, enemy, server) -> bool:
    """Fox.isPathClear: room for the jump"""
    from .placement import _replaceable
    for k in range(6):
        x, z = math.floor(mob.x + (enemy.x - mob.x) * k / 6), math.floor(mob.z + (enemy.z - mob.z) * k / 6)
        for up in (1, 2, 3):
            state = server.get_block_at(x, math.floor(mob.y + up), z)
            if state is None or not _replaceable(state):
                return False
    return True


def _start_pounce(mob, enemy) -> None:
    fox = mob.fox
    way = enemy.x - mob.x, enemy.y - mob.y, enemy.z - mob.z
    length = math.hypot(*way) or 1.0
    mob.nav.stop()
    fox.rest()
    fox.pouncing, fox.doing = True, "pounce"
    mob.pitch = 0.0
    mob.vx, mob.vz = way[0] / length * 0.8, way[2] / length * 0.8
    mob.vy = 0.9 + 0.08                             # mob_physics.move takes the gravity off first
    mob.on_ground, mob.support, mob.airborne = False, None, True


def _pounce(mob, server) -> bool:
    """FoxPounceGoal in the air and just after"""
    from .animals import _queue
    from .random_ticks import _name_props
    fox, enemy = mob.fox, mob.prey
    if enemy is None or (mob.on_ground and abs(mob.pitch) < 15.0):
        fox.pouncing = mob.airborne = False
        fox.doing, mob.pitch = None, 0.0
        return False
    if not mob.on_ground:                           # LivingEntity.travel
        mob.vx *= 0.91
        mob.vz *= 0.91
    yaw = math.degrees(math.atan2(-(enemy.x - mob.x), enemy.z - mob.z))
    mob.yaw = yaw
    if mob.vy * mob.vy < 0.03 and mob.pitch != 0.0:
        mob.pitch -= 0.2 * mob.pitch
    else:
        mob.pitch = -math.degrees(math.atan2(mob.vy, math.hypot(mob.vx, mob.vz)))
    if mob.distance_squared_to(enemy.x, enemy.y, enemy.z) <= 4.0:
        _queue(server, ("bite", mob, enemy))
    elif mob.pitch > 0.0 and mob.on_ground and _name_props(server.get_block_at(*_block(mob)))[0] == "minecraft:snow":
        mob.pitch, mob.vx, mob.vz = 60.0, 0.0, 0.0
        wolf._forget(mob)
        fox.pouncing = mob.airborne = False
        fox.doing, fox.stuck = None, STUCK_TICKS
    return True


# ---------------------------------------------------------------- rest

def _seek_shelter(mob, server, speed: float) -> bool:
    """SeekShelterGoal: out of the sun, or from a thunderstorm"""
    fox = mob.fox
    if fox.doing == "shelter":
        if _go(mob, server, speed * SHELTER):
            return True
        fox.doing = None
        return False
    if fox.sleeping or (mob.age_ticks + mob.entity_id) % 2:
        return False
    if getattr(server, "weather", "clear") != "thunder":
        fox.shelter_wait -= 2
        if fox.shelter_wait > 0:
            return False
        fox.shelter_wait = 100
        if not _is_day(server):
            return False
    x, y, z = _block(mob)
    if not _open_sky(server, x, y, z):
        return False
    for _ in range(10):                             # FleeSunGoal.getHidePos
        at = x + _rng.randrange(20) - 10, y + _rng.randrange(6) - 3, z + _rng.randrange(20) - 10
        if not _open_sky(server, *at) and _dark(server, *at):
            _begin(mob, "shelter")
            fox.way = at[0] + 0.5, float(at[1]), at[2] + 0.5
            return _go(mob, server, speed * SHELTER)
    return False


def _sleep(mob, server) -> bool:
    """SleepGoal"""
    fox = mob.fox
    if not fox.sleeping:
        if abs(mob.vx) > 0.003 or abs(mob.vz) > 0.003 or mob.target_x is not None or not mob.on_ground:
            return False
        if fox.sleep_wait > 0:
            fox.sleep_wait -= 1
            return False
    if (mob.age_ticks + mob.entity_id) % 4 == 0:
        sleeps = _is_day(server) and _sheltered(mob, server) and not _alarmed(mob, server)
        if fox.sleeping and not sleeps:
            fox.rest()
            fox.sleep_wait = _rng.randrange(SLEEP_WAIT)
        elif sleeps and not fox.sleeping:
            _begin(mob, "sleep")
            fox.rest()
            fox.sleeping = True
    if fox.sleeping:
        mob.vx = mob.vz = 0.0
    return fox.sleeping


def _sit(mob, server) -> bool:
    """PerchAndSearchGoal: it sits down and looks around"""
    fox = mob.fox
    if fox.doing != "sit":
        if ((mob.age_ticks + mob.entity_id) % 2 or _rng.random() >= 0.02 or mob.target_x is not None or not mob.nav.done
                or _alarmed(mob, server)):
            return False
        _begin(mob, "sit")
        fox.looks, fox.look_ticks = 2 + _rng.randrange(3) + 1, 0
    fox.look_ticks -= 1
    mob.wander_cooldown -= 1
    if fox.look_ticks <= 0:
        fox.looks, fox.look_ticks = fox.looks - 1, 80 + _rng.randrange(20)
        angle = _rng.random() * math.tau
        fox.look = math.cos(angle), math.sin(angle)
    if fox.looks <= 0 or mob.wander_cooldown <= 0:
        fox.doing, fox.sitting = None, False
        return False
    fox.sitting = True
    mob.vx = mob.vz = 0.0
    mob._look_at(mob.x + fox.look[0], mob.y, mob.z + fox.look[1])
    return True


# ---------------------------------------------------------------- food and finds

def _ripe(server, x: int, y: int, z: int) -> bool:
    from .random_ticks import _name_props
    name, props = _name_props(server.get_block_at(x, y, z))
    return (int(props["age"]) >= 2 if name == "minecraft:sweet_berry_bush"
            else name in ("minecraft:cave_vines", "minecraft:cave_vines_plant") and props.get("berries") == "true")


def _pick_berries(mob, server, speed: float) -> bool:
    """FoxEatBerriesGoal"""
    from .animals import _queue
    fox = mob.fox
    if fox.doing != "berries":
        fox.bush_wait -= 1
        if fox.bush_wait > 0:
            return False
        fox.bush_wait = 200 + _rng.randrange(200)
        fox.bush = rabbit.find_block(mob, server, 12, _ripe)
        if fox.bush is None:
            return False
        _begin(mob, "berries")
        fox.bush_ticks = fox.picking = 0
    x, y, z = fox.bush
    if fox.bush_ticks > 1200 or not _ripe(server, x, y, z):
        fox.doing = None
        return False
    if mob.distance_squared_to(x + 0.5, y + 1.5, z + 0.5) < 4.0:
        mob.vx = mob.vz = 0.0
        fox.picking += 1
        if fox.picking > STUCK_TICKS:
            fox.doing = None
            _queue(server, ("fox", mob, "pick", fox.bush))
        return True
    if fox.bush_ticks % 100 == 0:
        fox.way = x + 0.5, y + 1.0, z + 0.5
    fox.bush_ticks += 1
    if _rng.random() < 0.05:
        _sound(mob, server, "sniff")
    _go(mob, server, speed * TO_FOOD)
    return True


def _fetch(mob, server, speed: float) -> bool:
    """FoxSearchForItemsGoal"""
    from .pathfinding import walk
    fox = mob.fox
    if item(mob, MAIN) is not None:
        return False
    if fox.doing != "fetch":
        if (mob.age_ticks + mob.entity_id) % 2 or mob.target_x is not None or _rng.randrange(5):
            return False
        fox.wants = next((entity for entity in _items_near(mob, server) if _within(mob, entity, 8.0, 8.0, 8.0)), None)
        if fox.wants is None:
            return False
        _begin(mob, "fetch")
    found = fox.wants
    if (server.entity_manager.get_entity(found.entity_id) is found and _within(mob, found, 9.0, 9.0, 9.0)
            and walk(mob, server, found.x, found.y, found.z, speed * TO_FOOD)):
        return True
    fox.doing = fox.wants = None
    return False


async def run_event(mob, server, what: str, value) -> None:
    """What the clients see of it, and the berries"""
    if what == "taken":
        from handlers.play.join import _send_collect_entity
        for player in server.get_online_players():
            if mob.entity_id in player.tracked_entities:
                await _send_collect_entity(player, value, mob.entity_id, 1)
    elif what == "crumbs":
        from handlers.play.blocks import _broadcast_block_break_effect
        await _broadcast_block_break_effect(server, None, *value, server.get_block_at(*value))
    elif (getattr(server, "gamerules", None) or {}).get("mobGriefing", True) and _ripe(server, *value):
        from .inventory import ItemStack
        from .random_ticks import _name_props
        from .simple_interactions import pick_glow_berries, pick_sweet_berries
        state = server.get_block_at(*value)
        if _name_props(state)[0] == "minecraft:sweet_berry_bush":
            keeps = item(mob, MAIN) is None
            if keeps:
                set_item(mob, MAIN, ItemStack("minecraft:sweet_berries", 1))
            await pick_sweet_berries(server, *value, state, mob, int(keeps))
        else:
            await pick_glow_berries(server, *value, state, mob)


# ---------------------------------------------------------------- clients and NBT

def own_data(mob) -> tuple:
    fox = mob.fox
    flags = ((fox.sitting and _SITTING) | (_CROUCHING if fox.crouching else 0) | (fox.interested and _INTERESTED)
             | (fox.pouncing and _POUNCING) | (fox.sleeping and _SLEEPING) | (_STUCK if fox.stuck else 0)
             | (fox.defending and _DEFENDING))
    first, second = (*fox.trusted, None, None)[:2]
    return (17, "int", COATS[mob.coat]), (18, "byte", int(flags)), (19, "uuid", first), (20, "uuid", second)


def save(mob, tag: dict) -> None:
    from protocol.nbt import NbtByte
    from .entity_nbt import uuid_to_nbt
    fox = mob.fox
    tag.update(Trusted=[uuid_to_nbt(who) for who in fox.trusted], Sleeping=NbtByte(fox.sleeping), Type=mob.coat,
               Sitting=NbtByte(fox.sitting), Crouching=NbtByte(bool(fox.crouching)))


def load(mob, tag: dict) -> None:
    from .entity_nbt import uuid_from_nbt
    from .snbt import number
    fox = mob.fox
    trusted = tag.get("Trusted")
    fox.trusted = []
    for entry in trusted if isinstance(trusted, list) else ():
        trust(mob, uuid_from_nbt(entry))
    mob.coat = tag.get("Type") if tag.get("Type") in COATS else "red"
    fox.sleeping, fox.sitting = bool(number(tag.get("Sleeping"))), bool(number(tag.get("Sitting")))
    fox.crouching = 0                               # it has no prey yet
