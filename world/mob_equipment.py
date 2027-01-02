"""What mobs hold and wear (Mob, 1.21.1): slots, spawning with equipment, NBT, the clients' view and drops.

``mob.equipment`` holds six items or None in the order of the Set Equipment packet: main hand, off hand, feet, legs,
chest, head. Change it with ``set_item``. Of the mobs only foxes pick up items (world/fox.py).
"""

from __future__ import annotations

import datetime
import random

from protocol.nbt import NbtFloat

MAIN, OFF, FEET, LEGS, CHEST, HEAD = range(6)
SLOTS = 6
DROP_CHANCE = 0.085
_MATERIALS = ("leather", "golden", "chainmail", "iron", "diamond")
_PIECES = {FEET: "boots", LEGS: "leggings", CHEST: "chestplate", HEAD: "helmet"}
_PYMC = "pymc"
_rng = random.Random()


def item(mob, slot: int):
    stack = mob.equipment[slot]
    return None if stack is None or stack.is_empty else stack


def set_item(mob, slot: int, stack, components: dict | None = None) -> None:
    """LivingEntity.setItemSlot. ``components``: the ones of the saved item PyMC does not know."""
    mob.equipment[slot] = None if stack is None or stack.is_empty else stack
    mob.item_components[slot] = components or {}
    mob.equipment_version += 1


def holds_bow(mob) -> bool:
    held = mob.equipment[MAIN]
    return held is not None and held.item_id == "minecraft:bow"


def armor_items(mob) -> list:
    return mob.equipment[FEET:]


def weapon_damage(mob) -> float:
    """What the held item adds to generic.attack_damage, with Sharpness"""
    from .combat_rules import ATTACK_DAMAGE, FIST_DAMAGE
    from .item_properties import sharpness_damage_bonus
    held = item(mob, MAIN)
    if held is None:
        return 0.0
    return ATTACK_DAMAGE.get(held.item_id, FIST_DAMAGE) - FIST_DAMAGE + sharpness_damage_bonus(held)


# ---------------------------------------------------------------- spawning

def finalize_spawn(mob, rng, server, today: datetime.date | None = None) -> None:
    """Mob.populateDefaultEquipmentSlots and populateDefaultEquipmentEnchantments of zombies and skeletons"""
    from .monsters import SKELETONS, ZOMBIES, special_multiplier
    if mob.mob_type not in ZOMBIES and mob.mob_type not in SKELETONS:
        return
    from .inventory import ItemStack
    multiplier = special_multiplier(server)
    hard = _is_hard(server)
    if rng.random() < 0.15 * multiplier:
        material = rng.randrange(2) + sum(rng.random() < 0.095 for _ in range(3))
        for slot in (FEET, LEGS, CHEST, HEAD):
            if slot != FEET and rng.random() < (0.1 if hard else 0.25):
                break
            set_item(mob, slot, ItemStack(f"minecraft:{_MATERIALS[material]}_{_PIECES[slot]}", 1))
    if mob.mob_type in SKELETONS:
        set_item(mob, MAIN, ItemStack("minecraft:bow", 1))
    elif rng.random() < (0.05 if hard else 0.01):
        set_item(mob, MAIN, ItemStack("minecraft:iron_sword" if rng.randrange(3) == 0 else "minecraft:iron_shovel", 1))
    for slot in range(SLOTS):
        if slot != OFF and item(mob, slot) and rng.random() < (0.25 if slot == MAIN else 0.5) * multiplier:
            _enchant(mob, slot, rng, multiplier)
    if item(mob, HEAD) is None:
        today = today or datetime.date.today()
        if (today.month, today.day) == (10, 31) and rng.random() < 0.25:
            set_item(mob, HEAD, ItemStack("minecraft:jack_o_lantern" if rng.random() < 0.1
                                          else "minecraft:carved_pumpkin", 1))
            mob.drop_chances[HEAD] = 0.0


def _is_hard(server) -> bool:
    return str((getattr(server, "config", None) or {}).get("difficulty", "normal")).lower() == "hard"


def _enchant(mob, slot: int, rng, multiplier: float) -> None:
    """The enchantment provider mob_spawn_equipment: a cost of 5 to 5 + 17 x multiplier"""
    from .enchanting import select_enchantments, with_enchantments
    stack = mob.equipment[slot]
    chosen = select_enchantments(rng, stack.item_id, 5 + rng.randint(0, int(multiplier * 17)))
    if chosen:
        _, stack.nbt = with_enchantments(stack.item_id, stack.nbt, chosen)
        mob.equipment_version += 1


# ---------------------------------------------------------------- the sun

def helmet_in_sun(mob, server) -> bool:
    """The helmet part of Zombie.aiStep and AbstractSkeleton.aiStep: it takes the damage. True when it helped."""
    from .item_properties import get_max_durability
    helmet = item(mob, HEAD)
    if helmet is None:
        return False
    limit = get_max_durability(helmet.item_id)
    if limit > 0:
        helmet.damage += _rng.randrange(2)
        if helmet.damage >= limit:
            set_item(mob, HEAD, None)
            server.entity_manager.mob_events.append(("status", mob, 49))    # the client shows it break
    return True


# ---------------------------------------------------------------- death

def drops(mob, killer) -> list:
    """Mob.dropCustomDeathLoot: a chance above 1 always drops the item as it is"""
    from .item_properties import get_enchantment_level, get_max_durability
    weapon = None
    if killer is not None:
        weapon = killer.inventory_obj.get_held_item_from_slot(killer.selected_hotbar_slot)
    out = []
    for slot in range(SLOTS):
        stack, chance = item(mob, slot), mob.drop_chances[slot]
        if stack is None or chance <= 0.0 or get_enchantment_level(stack, "vanishing_curse") > 0:
            continue
        always = chance > 1.0
        if killer is None and not always:
            continue
        if _rng.random() >= chance + 0.01 * get_enchantment_level(weapon, "looting"):
            continue
        limit = get_max_durability(stack.item_id)
        if not always and limit > 0:
            stack.damage = limit - _rng.randrange(1 + _rng.randrange(max(limit - 3, 1)))
        out.append(stack)
    return out


def experience(mob) -> int:
    """The part of Mob.getBaseExperienceReward for equipment that came with the mob"""
    return sum(1 + _rng.randrange(3) for slot in range(SLOTS) if item(mob, slot) and mob.drop_chances[slot] <= 1.0)


# ---------------------------------------------------------------- NBT

def item_to_nbt(stack, components: dict | None = None) -> dict:
    """ItemStack.CODEC. What only PyMC knows about an item is kept in custom_data, like in player files."""
    import json
    if stack is None or stack.is_empty:
        return {}
    out = dict(components or {})
    if stack.damage > 0:
        out["minecraft:damage"] = int(stack.damage)
    extra = dict(stack.nbt or {})
    enchantments = extra.pop("enchantments", None)
    if enchantments:
        out["minecraft:enchantments"] = {"levels": {_full(name): int(level) for name, level in enchantments.items()}}
    potion = extra.pop("potion", None)
    if potion:
        out["minecraft:potion_contents"] = {"potion": _full(str(potion))}
    if extra:
        out["minecraft:custom_data"] = out.get("minecraft:custom_data", {}) | {
            _PYMC: json.dumps(extra, ensure_ascii=False)}
    tag = {"id": stack.item_id, "count": int(stack.count)}
    if out:
        tag["components"] = out
    return tag


def _full(name: str) -> str:
    return name if ":" in name else "minecraft:" + name


def item_from_nbt(tag):
    """(ItemStack or None, the components PyMC does not know). An unknown item is no item."""
    import json
    from .inventory import ItemStack, is_known_item
    from .snbt import copy, number
    if not isinstance(tag, dict) or not isinstance(tag.get("id"), str) or not is_known_item(_full(tag["id"])):
        return None, {}
    count = int(number(tag.get("count", 1)))
    if count <= 0 or tag["id"].removeprefix("minecraft:") == "air":
        return None, {}
    given = tag.get("components")
    rest = {_full(key): copy(value) for key, value in given.items()} if isinstance(given, dict) else {}
    nbt: dict = {}
    custom = rest.get("minecraft:custom_data")
    if isinstance(custom, dict) and isinstance(custom.get(_PYMC), str):
        try:
            nbt = dict(json.loads(custom[_PYMC]))
        except (ValueError, TypeError):
            nbt = {}
        del custom[_PYMC]
        if not custom:
            del rest["minecraft:custom_data"]
    damage = max(0, int(number(rest.pop("minecraft:damage", 0))))
    enchantments = rest.pop("minecraft:enchantments", None)
    if isinstance(enchantments, dict):
        levels = enchantments["levels"] if isinstance(enchantments.get("levels"), dict) else enchantments
        nbt["enchantments"] = {str(name).removeprefix("minecraft:"): int(number(level))
                               for name, level in levels.items() if number(level) > 0}
    potion = rest.pop("minecraft:potion_contents", None)
    if isinstance(potion, str):
        nbt["potion"] = potion.removeprefix("minecraft:")
    elif isinstance(potion, dict):
        if set(potion) == {"potion"}:
            nbt["potion"] = str(potion["potion"]).removeprefix("minecraft:")
        else:
            rest["minecraft:potion_contents"] = potion
    return ItemStack(_full(tag["id"]), count, damage, nbt), rest


_LISTS = (("HandItems", "HandDropChances", MAIN, 2), ("ArmorItems", "ArmorDropChances", FEET, 4))


def save(mob, tag: dict) -> None:
    for items, chances, first, size in _LISTS:
        slots = range(first, first + size)
        tag[items] = [item_to_nbt(mob.equipment[slot], mob.item_components[slot]) for slot in slots]
        tag[chances] = [NbtFloat(mob.drop_chances[slot]) for slot in slots]


def load(mob, tag: dict) -> None:
    from .snbt import is_number, number
    for items, chances, first, size in _LISTS:
        given, odds = tag.get(items), tag.get(chances)
        for k in range(size):
            stack, rest = item_from_nbt(given[k]) if isinstance(given, list) and k < len(given) else (None, {})
            set_item(mob, first + k, stack, rest)
            known = isinstance(odds, list) and k < len(odds) and is_number(odds[k])
            mob.drop_chances[first + k] = float(number(odds[k])) if known else DROP_CHANCE


# ---------------------------------------------------------------- clients

def payload(mob) -> bytes:
    """Set Equipment with every slot, so that taken away items disappear as well"""
    from protocol.data_types import write_varint
    from .inventory import encode_slot_entry
    out = bytearray(write_varint(mob.entity_id))
    worn = list(mob.equipment)
    if mob.saddlebags is not None:
        worn.append(mob.saddlebags.items[1])        # EquipmentSlot.BODY
    for slot, stack in enumerate(worn):
        out.append(slot | (0x80 if slot < len(worn) - 1 else 0))
        out += encode_slot_entry(stack)
    return bytes(out)


async def send(conn, mob) -> None:
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "entity_equipment")
    if pid is not None:
        await conn.send_packet(pid, payload(mob))


async def sync(server) -> None:
    """LivingEntity.detectEquipmentUpdates: only for mobs whose equipment changed"""
    players = None
    for mob in server.entity_manager.of_kind("mob"):
        if mob.equipment_version == mob.sent_equipment:
            continue
        mob.sent_equipment = mob.equipment_version
        if players is None:
            players = [p for p in server.get_online_players() if p.protocol_version == 767]
        for conn in players:
            if mob.entity_id in conn.tracked_entities:
                await send(conn, mob)
