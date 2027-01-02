"""Horses, donkeys, mules and llamas: taming, food, saddle, armor and chest (vanilla 1.21.1 AbstractHorse and its subclasses).

Who sits on them and how they are steered: world/riding.py. What only llamas do: world/llama.py.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from . import llama

KINDS = ("horse", "donkey", "mule", *llama.KINDS)
CHESTED = KINDS[1:]
SADDLE, ARMOR, CHEST = 0, 1, 2                      # slots of the menu
CHEST_ROWS, CHEST_COLUMNS = 3, 5
MAX_TEMPER = 100
COLORS, MARKINGS = 7, 5
EVENT_SMOKE, EVENT_HEARTS = 6, 7
# armor points and toughness of the armor items for horses
BODY_ARMOR = {"minecraft:leather_horse_armor": (3, 0.0), "minecraft:iron_horse_armor": (5, 0.0),
              "minecraft:golden_horse_armor": (7, 0.0), "minecraft:diamond_horse_armor": (11, 2.0)}
# handleEating: health, seconds a foal grows, temper
FOOD = {"minecraft:wheat": (2.0, 20, 3), "minecraft:sugar": (1.0, 30, 3), "minecraft:hay_block": (20.0, 180, 0),
        "minecraft:apple": (3.0, 60, 3), "minecraft:golden_carrot": (4.0, 60, 5),
        "minecraft:golden_apple": (10.0, 240, 10), "minecraft:enchanted_golden_apple": (10.0, 240, 10)}
LOVE_FOOD = ("minecraft:golden_carrot", "minecraft:golden_apple", "minecraft:enchanted_golden_apple")
# setOffspringAttributes: lowest and highest value that a horse is born with
RANGES = {"generic.max_health": (15.0, 30.0), "generic.jump_strength": (0.4, 1.0),
          "generic.movement_speed": (0.1125, 0.3375)}
_rng = random.Random()


def factor(modifier: float) -> float:
    """What the speed modifier of a goal makes of the walking speed: it counts twice, MoveControl sets both the
    speed and the input."""
    return modifier * modifier


@dataclass
class Saddlebags:
    """What a horse wears and carries, in the order of its menu: saddle, armor, then the chest."""
    kind: str                                       # one of KINDS
    type: str = "horse"                             # for the menu code: world/inventory_interactions.py
    items: list = field(default_factory=lambda: [None, None])


def stack_in(mob, slot: int):
    stack = mob.saddlebags.items[slot]
    return None if stack is None or stack.is_empty else stack


def saddled(mob) -> bool:
    return mob.saddlebags is not None and stack_in(mob, SADDLE) is not None


def chested(mob) -> bool:
    return len(mob.saddlebags.items) > CHEST


def columns(mob) -> int:
    """getInventoryColumns of one with a chest"""
    return CHEST_COLUMNS if mob.llama is None else mob.llama.strength


def voice_of(mob) -> str:
    """The name in its sounds"""
    return mob.mob_type if mob.llama is None else "llama"


def set_chest(mob, chest: bool) -> None:
    mob.saddlebags.items = mob.saddlebags.items[:CHEST] + [None] * (CHEST_ROWS * columns(mob) if chest else 0)


def may_place(bags: Saddlebags, slot: int, item_id: str) -> bool:
    if bags.kind in llama.KINDS and slot <= ARMOR:
        from .animals import item_tag
        return slot == ARMOR and item_id in item_tag("wool_carpets")
    if slot == SADDLE:
        return item_id == "minecraft:saddle"
    return slot > ARMOR or (bags.kind == "horse" and item_id in BODY_ARMOR)


def quick_move_slots(bags: Saddlebags, item) -> list[int] | None:
    """HorseInventoryMenu.quickMoveStack from the player's side. None: only between the inventory and the hotbar"""
    for slot in (ARMOR, SADDLE):
        if may_place(bags, slot, item.item_id) and (bags.items[slot] is None or bags.items[slot].is_empty):
            return [slot]
    chest = range(CHEST, len(bags.items))
    free = any((there := bags.items[slot]) is None or there.is_empty
               or (item.can_stack_with(there) and there.count < there.max_stack_size) for slot in chest)
    return list(chest) if free else None


# ---------------------------------------------------------------- what the clients and the saves see

def flags(mob) -> int:
    """AbstractHorse.DATA_ID_FLAGS"""
    return ((2 if mob.tame else 0) | (4 if saddled(mob) else 0) | (8 if mob.bred else 0) | (16 if mob.grazing else 0)
            | (32 if mob.rearing else 0) | (64 if mob.mouth_open else 0))


def save(mob, tag: dict) -> None:
    from protocol.nbt import NbtByte, NbtFloat
    from .entity_nbt import uuid_to_nbt
    from .mob_equipment import item_to_nbt
    tag.update(EatingHaystack=NbtByte(int(mob.grazing > 0)), Bred=NbtByte(int(mob.bred)), Temper=mob.temper,
               Tame=NbtByte(int(mob.tame)))
    if mob.owner is not None:
        tag["Owner"] = uuid_to_nbt(mob.owner)
    if saddled(mob):
        tag["SaddleItem"] = item_to_nbt(stack_in(mob, SADDLE))
    if mob.mob_type == "horse":
        tag["Variant"] = mob.coat
    else:
        if mob.llama is not None:
            tag.update(Variant=mob.coat, Strength=mob.llama.strength)
        if mob.mob_type == "trader_llama":
            tag["DespawnDelay"] = mob.llama.stays
        tag["ChestedHorse"] = NbtByte(int(chested(mob)))
        if chested(mob):
            tag["Items"] = [item_to_nbt(stack) | {"Slot": NbtByte(slot)} for slot, stack in
                            enumerate(mob.saddlebags.items[CHEST:]) if stack is not None and not stack.is_empty]
    if stack_in(mob, ARMOR) is not None:
        tag["body_armor_item"] = item_to_nbt(stack_in(mob, ARMOR))
        tag["body_armor_drop_chance"] = NbtFloat(2.0)


def load(mob, tag: dict) -> None:
    from .entity_nbt import _as_type, uuid_from_nbt
    from .mob_equipment import item_from_nbt
    from .snbt import number
    mob.grazing = int(bool(number(tag.get("EatingHaystack"))))
    mob.bred, mob.tame = bool(number(tag.get("Bred"))), bool(number(tag.get("Tame")))
    mob.temper = _as_type(tag.get("Temper"), 0)
    mob.owner = uuid_from_nbt(tag.get("Owner")) or mob.owner
    if mob.mob_type == "horse":
        mob.coat = int(number(tag.get("Variant"))) & 0xFFFF
    else:
        if mob.llama is not None:
            mob.llama.strength = llama.clamp_strength(int(number(tag.get("Strength"))))
            mob.coat = max(0, min(llama.COATS - 1, int(number(tag.get("Variant")))))
            mob.llama.stays = _as_type(tag.get("DespawnDelay"), mob.llama.stays)
        set_chest(mob, bool(number(tag.get("ChestedHorse"))))
        for entry in tag["Items"] if chested(mob) and isinstance(tag.get("Items"), list) else ():
            slot = int(number(entry.get("Slot"))) & 255 if isinstance(entry, dict) else 255
            if slot < len(mob.saddlebags.items) - CHEST:
                mob.saddlebags.items[CHEST + slot] = item_from_nbt(entry)[0]
    saddle = item_from_nbt(tag.get("SaddleItem"))[0]
    mob.saddlebags.items[SADDLE] = saddle if saddle is not None and may_place(mob.saddlebags, SADDLE, saddle.item_id) else None
    armor = item_from_nbt(tag.get("body_armor_item"))[0]
    mob.saddlebags.items[ARMOR] = armor if armor is not None and may_place(mob.saddlebags, ARMOR, armor.item_id) else None
    mob.worn = _worn(mob)


def drops(mob) -> list:
    """dropEquipment, and the armor: everything, whoever killed it. It carries nothing afterwards."""
    from .inventory import ItemStack
    from .item_properties import get_enchantment_level
    out = [stack for stack in mob.saddlebags.items
           if stack is not None and not stack.is_empty and get_enchantment_level(stack, "vanishing_curse") <= 0]
    if chested(mob):
        out.append(ItemStack("minecraft:chest", 1))
    mob.saddlebags.items = [None, None]
    return out


# ---------------------------------------------------------------- where they come from

def _random_health(rng) -> float:
    return 15.0 + rng.randrange(8) + rng.randrange(9)


def finalize_spawn(mob, rng, group: dict) -> None:
    """Horse.finalizeSpawn and randomizeAttributes. A herd of horses shares the colour, not the markings."""
    values = mob.attributes
    values.set_base("generic.max_health", _random_health(rng))
    if mob.mob_type == "horse":
        color = group.setdefault("color", rng.randrange(COLORS))
        mob.coat = color | rng.randrange(MARKINGS) << 8
        values.set_base("generic.movement_speed", (0.45 + sum(rng.random() * 0.3 for _ in range(3))) * 0.25)
        values.set_base("generic.jump_strength", 0.4 + sum(rng.random() * 0.2 for _ in range(3)))
    if mob.llama is not None:
        llama.finalize_spawn(mob, rng, group)
    mob.set_health(mob.max_health)


def can_mate(mob, other) -> bool:
    if mob.llama is not None:
        return mob is not other and other.llama is not None and _can_parent(mob) and _can_parent(other)
    return (mob is not other and mob.mob_type in ("horse", "donkey") and other.mob_type in ("horse", "donkey")
            and _can_parent(mob) and _can_parent(other))


def _can_parent(mob) -> bool:
    return mob.passenger is None and mob.tame and mob.age >= 0 and mob.health >= mob.max_health and mob.in_love > 0


def child_type(mob, partner) -> str:
    return mob.mob_type if mob.mob_type == partner.mob_type or mob.llama is not None else "mule"


def inherit(child, mob, partner) -> None:
    """getBreedOffspring"""
    if mob.mob_type == "mule":                      # from a spawn egg
        return
    if child.mob_type == "horse":
        roll = _rng.randrange(9)
        color = mob.coat if roll < 4 else partner.coat if roll < 8 else _rng.randrange(COLORS)
        roll = _rng.randrange(5)
        marks = mob.coat if roll < 2 else partner.coat if roll < 4 else _rng.randrange(MARKINGS) << 8
        child.coat = color & 0xFF | marks & 0xFF00
    if child.llama is not None:
        llama.inherit(child, mob, partner)
    for name, (low, high) in RANGES.items():
        child.attributes.set_base(name, _mixed(_base(mob, name), _base(partner, name), low, high))
    child.set_health(child.max_health)


def _base(mob, name: str) -> float:
    instance = mob.attributes.instances.get(name)
    return mob.attributes.default(name) if instance is None else instance.base


def _mixed(first: float, second: float, low: float, high: float) -> float:
    """createOffspringAttribute"""
    first, second = (max(low, min(high, value)) for value in (first, second))
    spread = abs(first - second) + 0.15 * (high - low) * 2.0
    value = (first + second) / 2.0 + spread * ((_rng.random() + _rng.random() + _rng.random()) / 3.0 - 0.5)
    return high - (value - high) if value > high else low + (low - value) if value < low else value


# ---------------------------------------------------------------- behaviour

def _sound(mob, server, name: str, volume: float = 1.0, pitch: float = 1.0) -> None:
    from .animals import _queue
    _queue(server, ("sound", mob, name, volume, pitch))


def _voice(mob, server, name: str) -> None:
    _sound(mob, server, f"entity.{voice_of(mob)}.{name}", 0.8, (_rng.random() - _rng.random()) * 0.2 + 1.0)


def rear(mob) -> None:
    """standIfPossible; llamas cannot"""
    if mob.ai_enabled and mob.llama is None:
        mob.rearing, mob.grazing = 1, 0


def make_mad(mob, server) -> None:
    if not mob.rearing:
        rear(mob)
        _voice(mob, server, "angry")


def tame(mob, player, server) -> None:
    """tameWithName"""
    from .advancement_triggers import fire
    from .animals import _queue
    from .wolf import _uuid
    mob.tame, mob.owner = True, _uuid(player)
    fire(player, "tame_animal", server, entity=mob)
    _queue(server, ("status", mob, EVENT_HEARTS))


def max_temper(mob) -> int:
    return MAX_TEMPER if mob.llama is None else llama.MAX_TEMPER


def eat(mob, item_id: str, player, server) -> bool:
    """handleEating: True when it wanted the food"""
    from .animals import age_up, fall_in_love
    from .vibrations import post
    foods, love_foods = (FOOD, LOVE_FOOD) if mob.llama is None else (llama.FOOD, llama.LOVE_FOOD)
    health, seconds, temper = foods.get(item_id, (0.0, 0, 0))
    eaten = False
    if item_id in love_foods and mob.tame and mob.age == 0 and mob.in_love <= 0:
        fall_in_love(mob, player, server)
        eaten = True
    if mob.health < mob.max_health and health > 0.0:
        mob.set_health(mob.health + health)
        eaten = True
    if mob.age < 0 and seconds > 0:
        age_up(mob, seconds)
        eaten = True
    if temper > 0 and (eaten or not mob.tame) and mob.temper < max_temper(mob):
        mob.temper = max(0, min(max_temper(mob), mob.temper + temper))
        eaten = True
    if eaten and mob.llama is not None:
        _sound(mob, server, "entity.llama.eat", 1.0, (_rng.random() - _rng.random()) * 0.2 + 1.0)
    elif eaten:
        mob.mouth_open = 1
        _voice(mob, server, "eat")
        post(server, "eat", (mob.x, mob.y, mob.z), mob)
    return eaten


def _worn(mob) -> tuple:
    return tuple(None if (stack := stack_in(mob, slot)) is None else stack.item_id for slot in (SADDLE, ARMOR))


def _check_gear(mob, server) -> None:
    """containerChanged and onEquipItem: the sounds, and the clients see the armor"""
    worn = _worn(mob)
    if worn == mob.worn:
        return
    (saddle, armor), (old_saddle, old_armor) = worn, mob.worn
    mob.worn = worn
    if saddle and not old_saddle and mob.age_ticks > 20:
        _sound(mob, server, "entity.horse.saddle", 0.5)
    if armor != old_armor:
        mob.equipment_version += 1
        if armor and mob.llama is not None:
            _sound(mob, server, "entity.llama.swag")
        elif armor:
            material = armor.removeprefix("minecraft:").removesuffix("_horse_armor")
            _sound(mob, server, "item.armor.equip_" + {"golden": "gold"}.get(material, material))


def tick(mob, server) -> None:
    """The parts of aiStep and tick that run even with NoAI"""
    _check_gear(mob, server)
    if mob.llama is not None:
        llama.tick(mob)
    rider = mob.passenger
    if rider is not None and (not getattr(rider, "alive", True) or getattr(rider, "_dead", False)
                              or getattr(rider, "vehicle", None) is not mob):
        mob.passenger = None
    if _rng.randrange(900) == 0:
        mob.set_health(mob.health + 1.0)
    if mob.mouth_open:
        mob.mouth_open = 0 if mob.mouth_open > 30 else mob.mouth_open + 1
    if mob.rearing:
        mob.rearing = 0 if mob.rearing > 20 else mob.rearing + 1


def _graze(mob, server) -> None:
    from .random_ticks import _name_props
    if mob.grazing:
        mob.grazing = 0 if mob.grazing > 50 else mob.grazing + 1
    elif mob.passenger is None and _rng.randrange(300) == 0:
        below = server.get_block_at(math.floor(mob.x), math.floor(mob.y) - 1, math.floor(mob.z))
        mob.grazing = int(below is not None and _name_props(below)[0] == "minecraft:grass_block")


def goals(mob, server) -> bool:
    from . import animals
    _graze(mob, server)
    if mob.steered or mob.grazing or mob.rearing:   # isImmobile
        mob.vx = mob.vz = 0.0
        mob.target_x = mob.target_y = mob.target_z = None
        mob.nav.stop()
        if mob.steered and not mob.tame and not mob.rearing:
            _give_in_or_throw(mob, server)          # its rider steers a saddled one even so
        return True
    if mob.passenger is not None and not mob.tame and not (mob.panic_ticks or mob.panic_to):
        _run_around(mob, server)
        return True
    if animals.goals(mob, server):
        return True
    _rear_now_and_then(mob, server)
    mob._tick_passive_ai(server)
    return True


def _run_around(mob, server) -> None:
    """RunAroundLikeCrazyGoal: carries the rider about until it throws them off or is tame"""
    from . import pathfinding as pf
    from .fleeing import place_near
    mob.target_x = mob.target_y = mob.target_z = None
    if mob.crazy_to is None and mob.nav.done:
        mob.crazy_to = place_near(mob, server, 5, 4)
    if mob.crazy_to is not None and pf.plan(mob, server, *mob.crazy_to) is not None:
        mob.crazy_to = None
    pf.follow(mob, float(mob.profile["speed"]) * factor(1.2))
    _give_in_or_throw(mob, server)


def _give_in_or_throw(mob, server) -> None:
    from .animals import _queue
    if (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(25):
        return
    if _rng.randrange(max_temper(mob)) < mob.temper:
        tame(mob, mob.passenger, server)
        return
    mob.temper = min(max_temper(mob), mob.temper + 5)
    mob.throws_off = True                           # world/riding.py
    make_mad(mob, server)
    _queue(server, ("status", mob, EVENT_SMOKE))


def _rear_now_and_then(mob, server) -> None:
    """RandomStandGoal"""
    if (mob.age_ticks + mob.entity_id) % 2:
        return
    mob.next_rear += 1
    if mob.next_rear > 0 and _rng.randrange(1000) < mob.next_rear:
        mob.next_rear = -400
        if _rng.randrange(10) == 0:
            rear(mob)
            _voice(mob, server, "ambient")
