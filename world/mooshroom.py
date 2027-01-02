"""Mooshrooms: cows with mushrooms, and the stew they give (vanilla 1.21.1 MushroomCow)."""

from __future__ import annotations

import random

COATS = ("red", "brown")
MUTATE_CHANCE = 1024
_rng = random.Random()


def stew_of(item_id: str) -> tuple | None:
    """The effect that a brown one takes from a flower: (effect, ticks)"""
    from .animals import item_tag
    from .food import STEW_EFFECTS
    return STEW_EFFECTS.get(item_id.removeprefix("minecraft:")) if item_id in item_tag("small_flowers") else None


def child_coat(mob, partner) -> str:
    """getOffspringType"""
    if mob.coat == partner.coat and _rng.randrange(MUTATE_CHANCE) == 0:
        return "red" if mob.coat == "brown" else "brown"
    return _rng.choice((mob.coat, partner.coat))


def struck(mob, server) -> None:
    """thunderHit: the other colour, and no harm"""
    from .animals import _queue
    mob.coat = "brown" if mob.coat == "red" else "red"
    _queue(server, ("sound", mob, "entity.mooshroom.convert", 2.0, 1.0))


def milk(mob):
    """The stew for a bowl"""
    from .inventory import ItemStack
    if mob.stew is None:
        return ItemStack("minecraft:mushroom_stew", 1)
    (effect, ticks), mob.stew = mob.stew, None
    return ItemStack("minecraft:suspicious_stew", 1, nbt={"suspicious_stew_effects": [{"id": effect, "duration": ticks}]})


def shear(mob, server) -> list:
    """It becomes a cow. Returns the new entities: the cow and five mushrooms."""
    manager = server.entity_manager
    cow = manager.create_mob(mob.x, mob.y, mob.z, "cow")
    cow.yaw, cow.pitch = mob.yaw, mob.pitch
    cow.set_health(mob.health)
    for name in ("custom_name", "custom_name_visible", "persistent", "invulnerable"):
        setattr(cow, name, getattr(mob, name))
    manager.remove_entity(mob.entity_id)
    out = [cow]
    for _ in range(5):
        item = manager.create_item(mob.x, mob.y + float(mob.profile["height"]), mob.z, f"minecraft:{mob.coat}_mushroom", 1)
        item.pickup_delay = 0
        item.vx, item.vy, item.vz = _rng.random() * 0.2 - 0.1, 0.2, _rng.random() * 0.2 - 0.1
        out.append(item)
    return out


def save(mob, tag: dict) -> None:
    tag["Type"] = mob.coat
    if mob.stew is not None:
        tag["stew_effects"] = [{"id": "minecraft:" + mob.stew[0], "duration": mob.stew[1]}]


def load(mob, tag: dict) -> None:
    from .effects import EFFECT_IDS
    from .snbt import is_number, number
    mob.coat = tag["Type"] if tag.get("Type") in COATS else "red"
    effects = tag.get("stew_effects")
    if isinstance(effects, list) and effects and isinstance(effects[0], dict):
        name = str(effects[0].get("id", "")).removeprefix("minecraft:")
        ticks = effects[0].get("duration")
        if name in EFFECT_IDS:
            mob.stew = name, int(number(ticks)) if is_number(ticks) else 160
