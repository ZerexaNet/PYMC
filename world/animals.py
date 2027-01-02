"""Animals: age, love, breeding and the goals that come with them (vanilla 1.21.1).

AgeableMob, Animal, BreedGoal, TemptGoal, FollowParentGoal, EatBlockGoal and Chicken.aiStep. ``tick`` runs for every
living animal, ``goals`` decides the movement when one of these goals is active; otherwise the usual AI (native or
Python) runs. Rabbits, wolves and horses have more goals: world/rabbit.py, world/wolf.py, world/horse.py,
world/polar_bear.py, world/goat.py, world/fox.py, world/llama.py,
world/cat.py, world/parrot.py, world/panda.py.
"""

from __future__ import annotations

import math
import random
import uuid
from dataclasses import dataclass
from functools import lru_cache

from . import cat, fox, goat, horse, llama, mooshroom, panda, parrot, rabbit, wolf

BABY_AGE = -24000               # AgeableMob.BABY_START_AGE
BREED_COOLDOWN = 6000
LOVE_TICKS = 600
EVENT_LOVE, EVENT_EAT_GRASS = 18, 10
SOUND_NEUTRAL = 6
_rng = random.Random()


@dataclass(frozen=True)
class Species:
    food: str                   # item tag; "": nothing
    tempt_speed: float          # factors on the walking speed
    follow_speed: float
    also_tempts: frozenset = frozenset()
    breed_speed: float = 1.0
    tempted_by: str = ""        # item tag, when it is not the food


SPECIES = {
    "pig": Species("pig_food", 1.2, 1.1, frozenset({"minecraft:carrot_on_a_stick"})),
    "cow": Species("cow_food", 1.25, 1.25),
    "mooshroom": Species("cow_food", 1.25, 1.25),
    "sheep": Species("sheep_food", 1.1, 1.1),
    "chicken": Species("chicken_food", 1.0, 1.1),
    # their babies do not follow the parents, and wolves only beg
    "rabbit": Species("rabbit_food", rabbit.factor(1.0), 0.0, breed_speed=rabbit.factor(0.8)),
    "wolf": Species("wolf_food", 0.0, 0.0),
    "cat": Species("cat_food", cat.CREEP, 0.0, breed_speed=cat.WALK),
    "ocelot": Species("ocelot_food", cat.CREEP, 0.0, breed_speed=cat.WALK),
    "parrot": Species("", 0.0, 0.0),
    "panda": Species("panda_food", 1.0, 1.25 * 1.25),
    "polar_bear": Species("", 0.0, 1.25 * 1.25),
    "goat": Species("goat_food", goat.WALK, goat.WALK),
    "fox": Species("fox_food", 0.0, 1.25 * 1.25),           # food does not tempt them
} | dict.fromkeys(horse.KINDS, Species("horse_food", horse.factor(1.25), 1.0, tempted_by="horse_tempt_items")) | dict.fromkeys(
    llama.KINDS, Species("llama_food", horse.factor(1.25), 1.0, tempted_by="llama_tempt_items"))


@lru_cache(maxsize=None)
def item_tag(tag: str) -> frozenset[str]:
    from protocol.gamedata import item_names, load_data
    names = item_names()
    return frozenset(names[i] for i in load_data("tags_767.json")["minecraft:item"]["minecraft:" + tag])


def is_food(mob, item_id: str) -> bool:
    return mob.animal is not None and bool(mob.animal.food) and item_id in item_tag(mob.animal.food)


# ---------------------------------------------------------------- age and love

def set_age(mob, age: int) -> None:
    was_baby = mob.age < 0
    mob.age = int(age)
    if was_baby != (mob.age < 0):
        if mob.goat is not None:
            goat.grew(mob)
        mob.refresh_profile()


def age_up(mob, seconds: int, forced: bool = False) -> None:
    """AgeableMob.ageUp. With ``forced`` (food) the time skipped becomes the breeding cooldown of the grown animal."""
    old = mob.age
    new = min(0, old + seconds * 20)
    set_age(mob, new)
    if forced:
        mob.forced_age += new - old
    if mob.age == 0:
        set_age(mob, mob.forced_age)


def feeding_seconds(age: int) -> int:
    """AgeableMob.getSpeedUpSecondsWhenFeeding: a tenth of the time that is left."""
    return int(-age // 20 * 0.1)


def fall_in_love(mob, player, server) -> None:
    mob.in_love = LOVE_TICKS
    mob.partner, mob.love_time = None, 0
    try:
        mob.love_cause = uuid.UUID(str(player.uuid))
    except (ValueError, AttributeError):
        mob.love_cause = None
    _queue(server, ("status", mob, EVENT_LOVE))


def finalize_spawn(mob, rng, group: dict, server=None) -> None:
    """AgeableMob.finalizeSpawn: from the second animal of a group on, 1 in 20 is a baby (every rabbit, ocelot and polar bear,
    no wolf or parrot, 1 in 5 donkeys and pandas; of the foxes every one from the third on). Sheep.finalizeSpawn: the colour of a sheep that did not come from breeding or from saved data. See spawning.finalize_spawn."""
    if mob.goat is not None:
        goat.finalize_spawn(mob, rng)
    if mob.animal is not None:
        chance = {"rabbit": 1.0, "polar_bear": 1.0, "ocelot": 1.0, "wolf": -1.0, "parrot": -1.0, "donkey": 0.2, "mule": 0.2, "panda": 0.2}.get(mob.mob_type, 0.05)
        if mob.fox is not None:
            chance = 1.0 if group.get("animals", 0) > 1 else -1.0
        if group.get("animals", 0) > 0 and rng.random() <= chance:
            set_age(mob, BABY_AGE)
        group["animals"] = group.get("animals", 0) + 1
    if mob.mob_type in horse.KINDS:
        horse.finalize_spawn(mob, rng, group)
    if mob.fox is not None:
        fox.finalize_spawn(mob, rng, group, server)
    if mob.panda is not None:
        panda.finalize_spawn(mob, rng)
    if mob.cat is not None:
        cat.finalize_spawn(mob, rng, server)
    if mob.mob_type == "parrot":
        mob.coat = rng.randrange(parrot.COATS)
    if mob.mob_type == "rabbit":
        mob.coat = group.setdefault("coat", rabbit.random_coat(mob, server, rng))
    if mob.mob_type == "wolf":
        mob.coat = group.setdefault("coat", wolf.coat_of_biome(mob, server))
    if mob.mob_type == "sheep":
        roll = rng.randrange(100)
        mob.color = ("black" if roll < 5 else "gray" if roll < 10 else "light_gray" if roll < 15
                     else "brown" if roll < 18 else "pink" if rng.randrange(500) == 0 else "white")


def tick(mob, server) -> None:
    """The parts of aiStep that run even with NoAI."""
    if mob.age < 0:
        set_age(mob, mob.age + 1)
    elif mob.age > 0:
        mob.age -= 1
    if mob.in_love > 0:
        mob.in_love = 0 if mob.age != 0 else mob.in_love - 1
    if mob.saddlebags is not None:
        horse.tick(mob, server)
    if mob.mob_type == "chicken":
        if not mob.on_ground and mob.vy < 0:
            mob.vy *= 0.6
        if mob.age >= 0 and not _is_jockey(mob):
            mob.egg_time -= 1
            if mob.egg_time <= 0:
                mob.egg_time = _rng.randrange(6000) + 6000
                pitch = (_rng.random() - _rng.random()) * 0.2 + 1.0
                _queue(server, ("sound", mob, "entity.chicken.egg", 1.0, pitch))
                _drop(server, mob, "minecraft:egg")
                from .vibrations import post
                post(server, "entity_place", (mob.x, mob.y, mob.z), mob)


def _is_jockey(mob) -> bool:
    from .snbt import number
    return bool(number(mob.kept_nbt.get("IsChickenJockey")))


def _drop(server, mob, item_id: str):
    item = server.entity_manager.create_item(mob.x, mob.y, mob.z, item_id, 1)
    item.pickup_delay = 10
    _announce(server, item)
    return item


def _announce(server, entity) -> None:
    """The clients get the new entity in this tick (network/server.py)."""
    pending = getattr(server, "_pending_entity_spawns", None)
    if pending is not None:
        pending.append(entity.entity_id)


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    """The goals above the random stroll, by priority. True: one of them moved the mob in this tick."""
    active = (((mob.panic_ticks or mob.panic_to) and _panic(mob, server))
              or (mob.in_love > 0 and _breed(mob, server)) or _tempt(mob, server)
              or (mob.age < 0 and mob.animal.follow_speed and _follow_parent(mob, server))
              or (mob.mob_type == "sheep" and _eat_grass(mob, server)))
    if active:
        mob.target_x = mob.target_y = mob.target_z = None           # the stroll starts anew afterwards
        mob.look_time = 0
    return bool(active)


PANIC_SPEED = {"pig": 1.25, "cow": 2.0, "mooshroom": 2.0, "polar_bear": 4.0, "goat": 4.0, "fox": 2.2 * 2.2, "sheep": 1.25,
               "chicken": 1.4, "rabbit": rabbit.factor(2.2), "wolf": 1.5 * 1.5, "panda": 4.0, "cat": 1.5 * 1.5, **dict.fromkeys(horse.KINDS, horse.factor(1.2)),
               "trader_llama": horse.factor(2.0)}


def _panic(mob, server) -> bool:
    """PanicGoal: run to random places within 5 blocks for as long as the last damage is remembered"""
    from . import pathfinding
    from .fleeing import place_near
    if mob.panic_ticks > 0:
        mob.panic_ticks -= 1
    if mob.panic_to is None and mob.panic_ticks <= 0:
        return False
    if not mob.on_ground and not mob.in_water and not mob.nav.jumping and mob.flight is None:          # keeps the knockback
        return True
    speed = float(mob.profile.get("speed", 0.05)) * PANIC_SPEED.get(mob.mob_type, 1.25)
    if mob.panic_to is not None and pathfinding.follow(mob, speed):
        return True
    mob.panic_to = None
    if mob.panic_ticks <= 0:
        return False
    place = place_near(mob, server, 5, 4, _rng)
    if place is None:
        return False
    if pathfinding.plan(mob, server, *place) is not None:
        mob.panic_to = place[0], place[2]
        pathfinding.follow(mob, speed)
    return True


def _walk_to(mob, target, factor: float, stop_squared: float, server) -> None:
    from .pathfinding import walk
    if mob.distance_squared_to(target.x, target.y, target.z) < stop_squared:
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
        mob._look_at(target.x, target.y, target.z)
        return
    walk(mob, server, target.x, target.y, target.z, float(mob.profile.get("speed", 0.05)) * factor)


def _others(mob, server):
    manager = getattr(server, "entity_manager", None)
    return [other for other in manager.of_kind("mob")
            if other.mob_type == mob.mob_type and other is not mob and other.health > 0] if manager is not None else []


def _mates(mob, server) -> list:
    """Animal.canMate, but for the love"""
    if mob.mob_type in horse.KINDS:
        from .fleeing import mobs_by_type
        found = mobs_by_type(server)
        if mob.llama is not None:                   # a trader llama looks for its own kind only
            return [other for kind in ("llama", "trader_llama") if mob.mob_type in ("llama", kind)
                    for other in found.get(kind, ()) if horse.can_mate(mob, other)]
        return [other for kind in ("horse", "donkey") for other in found.get(kind, ()) if horse.can_mate(mob, other)]
    return [other for other in _others(mob, server)
            if mob.mob_type not in ("wolf", "cat") or wolf.can_mate(mob, other)]


def _nearest_mate(mob, server):
    """BreedGoal.getFreePartner"""
    near = [(d, other) for other in _mates(mob, server) if other.in_love > 0
            and (d := mob.distance_squared_to(other.x, other.y, other.z)) <= 64.0]
    return min(near, key=lambda pair: pair[0])[1] if near else None


def _breed(mob, server) -> bool:
    partner = mob.partner
    if partner is None or not partner.alive or partner.health <= 0 or partner.in_love <= 0:
        mob.love_time = 0
        partner = mob.partner = _nearest_mate(mob, server)
        if partner is None:
            return False
    _walk_to(mob, partner, mob.animal.breed_speed, 1.0, server)
    mob.love_time += 1
    if mob.love_time >= 60:
        if mob.distance_squared_to(partner.x, partner.y, partner.z) < 9.0:
            breed(mob, partner, server)
        mob.partner, mob.love_time = None, 0
    return True


def breed(mob, partner, server) -> None:
    """Animal.spawnChildFromBreeding"""
    child = offspring(mob, partner, server)
    child.x, child.y, child.z = mob.x, mob.y, mob.z
    if child.fox is not None:
        fox.trust_breeders(child, mob, partner)
    player = next((p for cause in (mob.love_cause, partner.love_cause) if cause is not None
                   for p in server.get_online_players() if str(getattr(p, "uuid", "")) == str(cause)), None)
    if player is not None:
        from .advancement_triggers import fire
        fire(player, "bred_animals", server, entity=mob, partner=partner, child=child)
    for parent in (mob, partner):
        set_age(parent, BREED_COOLDOWN)
        parent.in_love, parent.partner = 0, None
    server.entity_manager.add_entity(child)
    _announce(server, child)
    _queue(server, ("status", mob, EVENT_LOVE))
    if (getattr(server, "gamerules", None) or {}).get("doMobLoot", True):
        _announce(server, server.entity_manager.create_experience_orb(mob.x, mob.y, mob.z, _rng.randrange(7) + 1))


def offspring(mob, partner, server):
    """getBreedOffspring, as a baby. The caller places it and adds it to the world."""
    from .entities import MobEntity
    child = MobEntity(server.get_next_entity_id(), mob.x, mob.y, mob.z,
                      horse.child_type(mob, partner))
    if mob.mob_type in horse.KINDS:
        horse.inherit(child, mob, partner)
    elif mob.mob_type == "sheep":
        child.color = _mixed(mob.color, partner.color)
    elif mob.mob_type == "mooshroom":
        child.coat = mooshroom.child_coat(mob, partner)
    elif mob.goat is not None:
        goat.inherit(child, mob, partner)
    elif mob.panda is not None:
        panda.inherit(child, mob, partner)
    elif mob.fox is not None:
        child.coat = _rng.choice((mob.coat, partner.coat))
    elif mob.mob_type == "rabbit":
        child.coat = rabbit.child_coat(mob, partner, server)
    elif mob.mob_type in ("wolf", "cat"):           # getBreedOffspring
        child.coat = _rng.choice((mob.coat, partner.coat))
        if mob.tame:
            child.tame, child.owner, child.collar = True, mob.owner, _rng.choice((mob.collar, partner.collar))
            if mob.mob_type == "wolf":
                child.attributes.set_base("generic.max_health", wolf.TAME_HEALTH)
                child.set_health(wolf.TAME_HEALTH)
    set_age(child, BABY_AGE)
    return child


def _mixed(first: str, second: str) -> str:
    """Sheep.getOffspringColor: the dye the two dyes craft into, or the colour of either parent."""
    from .crafting import match_crafting_grid
    from .workstations import dye_color
    found = match_crafting_grid([f"minecraft:{first}_dye", f"minecraft:{second}_dye"], 2)
    return (dye_color(found[0]) if found else None) or _rng.choice((first, second))


def _tempting_players(server) -> list:
    """(player, items in its hands) of the players an animal can see, once per tick for all animals."""
    manager = getattr(server, "entity_manager", None)
    stamp = getattr(manager, "tick_stamp", None)
    cached = getattr(manager, "tempting", None)
    if cached is not None and stamp is not None and cached[0] == stamp:
        return cached[1]
    found = []
    for player in server.get_online_players():
        inventory = getattr(player, "inventory_obj", None)
        if inventory is None or player.gamemode == "spectator" or getattr(player, "_dead", False):
            continue
        stacks = (inventory.get_slot(player.selected_hotbar_slot), inventory.get_slot(40))
        items = {stack.item_id for stack in stacks if stack is not None and not stack.is_empty}
        if items:
            found.append((player, items))
    if manager is not None:
        manager.tempting = (stamp, found)
    return found


def _tempter(mob, server):
    """The nearest player with something it wants"""
    best, best_distance = None, math.inf
    for player, items in _tempting_players(server):
        if items.isdisjoint(item_tag(mob.animal.tempted_by or mob.animal.food)) and items.isdisjoint(mob.animal.also_tempts):
            continue
        reach = 8.0 if getattr(player, "sneaking", False) else 10.0             # LivingEntity.getVisibilityPercent
        distance = mob.distance_squared_to(player.x, player.y, player.z)
        if distance <= reach * reach and distance < best_distance:
            best, best_distance = player, distance
    return best


def _tempt(mob, server) -> bool:
    if mob.calm_down > 0:
        mob.calm_down -= 1
        return False
    best = _tempter(mob, server)
    if best is None:
        if mob.tempted:
            mob.tempted, mob.calm_down = False, 100
        return False
    mob.tempted = best
    _walk_to(mob, best, mob.animal.tempt_speed, 6.25, server)
    return True


def _follow_parent(mob, server) -> bool:
    parent = mob.parent
    if parent is None:
        if (mob.age_ticks + mob.entity_id) % 10:
            return False
        near = [(mob.distance_squared_to(o.x, o.y, o.z), o) for o in _others(mob, server)
                if o.age >= 0 and abs(o.x - mob.x) <= 8.0 and abs(o.z - mob.z) <= 8.0 and abs(o.y - mob.y) <= 4.0]
        if not near:
            return False
        parent = min(near, key=lambda pair: pair[0])[1]
    distance = mob.distance_squared_to(parent.x, parent.y, parent.z)
    if not parent.alive or parent.health <= 0 or distance < 9.0 or distance > 256.0:
        mob.parent = None
        return False
    mob.parent = parent
    _walk_to(mob, parent, mob.animal.follow_speed, 0.0, server)
    return True


def _grass_at(mob, server):
    """(position, is a grass block) of what the sheep can eat, or None."""
    from .random_ticks import _name_props
    x, y, z = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
    if _name_props(server.get_block_at(x, y, z))[0] == "minecraft:short_grass":
        return (x, y, z), False
    if _name_props(server.get_block_at(x, y - 1, z))[0] == "minecraft:grass_block":
        return (x, y - 1, z), True
    return None


def _eat_grass(mob, server) -> bool:
    if mob.eat_ticks <= 0:
        # goals start every second tick
        if (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(50 if mob.age < 0 else 1000):
            return False
        if _grass_at(mob, server) is None:
            return False
        mob.eat_ticks = 40
        _queue(server, ("status", mob, EVENT_EAT_GRASS))
    mob.eat_ticks -= 1
    mob.vx = mob.vz = 0.0
    if mob.eat_ticks == 4:
        _queue(server, ("eat", mob))
    return True


# ---------------------------------------------------------------- what the clients are told

def _queue(server, event: tuple) -> None:
    events = getattr(getattr(server, "entity_manager", None), "mob_events", None)
    if events is not None:
        events.append(event)


async def run_events(server) -> None:
    """Send what the mobs did in this tick (the entity tick itself is synchronous)."""
    manager = server.entity_manager
    if not manager.mob_events:
        return
    events, manager.mob_events = manager.mob_events, []
    for kind, mob, *values in events:
        if kind == "status":
            await _send_status(server, mob, *values)
        elif kind == "sound":
            await play_sound(server, mob, *values)
        elif kind == "burn":
            if mob.alive and mob.health > 0:
                from .monsters import burn
                await burn(mob, server, *values)
        elif kind == "bite":
            if mob.alive and mob.health > 0:
                await wolf.bite(mob, *values, server)
        elif kind == "ram":
            if mob.alive and mob.health > 0:
                await goat.strike(mob, *values, server)
        elif kind == "fox":
            if mob.alive and mob.health > 0:
                await fox.run_event(mob, server, *values)
        elif kind == "carrots":
            await rabbit.eat_carrots(mob, server, *values)
        elif kind.startswith("arrow_"):
            from .arrows import run_event
            await run_event(server, kind, mob, *values)
        elif kind.startswith("spit_"):
            from .spit import run_event
            await run_event(server, kind, mob, *values)
        elif kind == "moved":
            from handlers.play.entities import broadcast_teleport
            await broadcast_teleport(server, mob)
        elif mob.alive and mob.health > 0:
            await _eat(mob, server)


async def _send_status(server, mob, event: int) -> None:
    from protocol.data_types import write_byte, write_int
    from protocol.packet_map import get_clientbound_packet
    for player in server.get_online_players():
        if mob.entity_id in player.tracked_entities:
            pid = get_clientbound_packet(player.protocol_version, "entity_status")
            if pid is not None:
                await player.send_packet(pid, write_int(mob.entity_id) + write_byte(event))


async def play_sound(server, mob, sound: str, volume: float = 1.0, pitch: float = 1.0, category: int = SOUND_NEUTRAL,
                     exclude=None) -> None:
    if hasattr(server, "play_sound"):           # play_sound takes a block position and adds a half
        await server.play_sound((mob.x - 0.5, mob.y - 0.5, mob.z - 0.5), "minecraft:" + sound, volume, pitch,
                                category, exclude=exclude)


async def _eat(mob, server) -> None:
    """EatBlockGoal.tick at the bite, and Sheep.ate"""
    found = _grass_at(mob, server)
    if found is None:
        return
    pos, is_block = found
    if (getattr(server, "gamerules", None) or {}).get("mobGriefing", True):
        from handlers.play.blocks import _broadcast_block_break_effect, _broadcast_block_change
        from .blocks import AIR, DIRT
        from .editing import set_world_block
        await _broadcast_block_break_effect(server, None, *pos, server.get_block_at(*pos))
        state = DIRT if is_block else AIR
        set_world_block(server, *pos, state, flags=2 if is_block else 3, by_player=False)
        await _broadcast_block_change(server, *pos, state)
    from .vibrations import post
    post(server, "eat", (mob.x, mob.y, mob.z), mob)
    mob.sheared = False
    if mob.age < 0:
        age_up(mob, 60)
