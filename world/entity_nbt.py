"""Entities as vanilla 1.21.1 NBT: what /data shows, /summon and /data merge take and the world saves.

Entity.saveWithoutId and load, LivingEntity, Mob and the subclasses add their own fields. PyMC acts on the fields
handled in ``save_mob`` and ``load_mob``; the ones in ``_KEPT`` are remembered and saved again, but do nothing yet
(the saddle of a pig, ...). Like in vanilla, unknown fields are dropped.
"""

from __future__ import annotations

import json
import math
import uuid

from protocol.nbt import NbtByte, NbtDouble, NbtFloat, NbtIntArray, NbtShort

from . import fox, goat, horse, mob_equipment, mooshroom, panda
from .monsters import ZOMBIES, set_baby
from .rabbit import COATS
from .slime import set_size
from .snbt import copy, is_number, number
from .cat import COATS as CAT_COATS
from .wolf import COATS as WOLF_COATS

_DYES = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan", "purple",
         "blue", "brown", "green", "red", "black")

# key -> default. Fields whose default is None are only there when they were set.
_KEPT_ALL = {
    "FallDistance": NbtFloat(0.0), "Air": NbtShort(300), "PortalCooldown": 0,
    "TicksFrozen": None, "HasVisualFire": None, "HurtByTimestamp": 0, "FallFlying": NbtByte(0),
    "Brain": {"memories": {}}, "CanPickUpLoot": NbtByte(0),
    "body_armor_item": None, "body_armor_drop_chance": None, "leash": None, "LeftHanded": NbtByte(0),
    "DeathLootTable": None, "DeathLootTableSeed": None}
_KEPT = {
    "pig": {"Saddle": NbtByte(0)},
    "cow": {},
    "sheep": {},
    "rabbit": {},
    "wolf": {},
    "mooshroom": {}, "polar_bear": {}, "goat": {}, "fox": {"CanPickUpLoot": NbtByte(1)},
    "horse": {}, "donkey": {}, "mule": {}, "llama": {}, "trader_llama": {},
    "cat": {}, "ocelot": {}, "parrot": {}, "panda": {"CanPickUpLoot": NbtByte(1)},
    "chicken": {"IsChickenJockey": NbtByte(0)},
    "zombie": {"CanBreakDoors": NbtByte(0), "InWaterTime": -1, "DrownedConversionTime": -1},
    "skeleton": {"StrayConversionTime": -1},
    "creeper": {"powered": None, "Fuse": NbtShort(30), "ExplosionRadius": NbtByte(3), "ignited": NbtByte(0)},
    "spider": {},
    "bogged": {"sheared": NbtByte(0)},
}
_KEPT["slime"] = {"wasOnGround": NbtByte(0)}
_KEPT["enderman"] = {"carriedBlockState": None, "AngerTime": 0, "AngryAt": None}
_KEPT["husk"] = _KEPT["zombie"]
_KEPT["zombie_villager"] = _KEPT["zombie"] | {
    "VillagerData": {"type": "minecraft:plains", "profession": "minecraft:none", "level": 1}, "Gossips": None,
    "Offers": None, "ConversionTime": -1, "ConversionPlayer": None, "Xp": 0}
_FLAGS = {"CustomNameVisible": "custom_name_visible", "Silent": "silent", "NoGravity": "no_gravity",
          "Glowing": "glowing"}


def _flag(value) -> NbtByte:
    return NbtByte(1 if value else 0)


def _doubles(*values) -> list:
    return [NbtDouble(float(v)) for v in values]


def uuid_to_nbt(value: uuid.UUID) -> NbtIntArray:
    whole = value.int
    parts = [(whole >> shift) & 0xFFFFFFFF for shift in (96, 64, 32, 0)]
    return NbtIntArray([p - (1 << 32) if p >= 1 << 31 else p for p in parts])


def uuid_from_nbt(tag) -> uuid.UUID | None:
    if not isinstance(tag, NbtIntArray) or len(tag.values) != 4:
        return None
    whole = 0
    for part in tag.values:
        whole = whole << 32 | (part & 0xFFFFFFFF)
    return uuid.UUID(int=whole)


def _type_name(entity) -> str:
    name = str(getattr(entity, "mob_type", None) or getattr(entity, "variant", None) or entity.kind).split(":")[-1]
    return "minecraft:" + {"orb": "experience_orb"}.get(name, name)


def save(entity) -> dict:
    """NbtPredicate.getEntityTagToCompare: the entity without its id."""
    from .entities import MobEntity
    if hasattr(entity, "inventory_obj"):
        return save_player(entity)
    tag = {
        "Pos": _doubles(entity.x, entity.y, entity.z),
        "Motion": _doubles(entity.vx, entity.vy, entity.vz),
        "Rotation": [NbtFloat(float(entity.yaw)), NbtFloat(float(entity.pitch))],
    }
    if isinstance(entity, MobEntity):
        save_mob(entity, tag)
        return tag
    tag["OnGround"] = _flag(entity.on_ground)
    tag["UUID"] = uuid_to_nbt(entity.uuid_value)
    if entity.kind == "item":
        stack = entity.item_stack()
        tag.update(Health=NbtShort(5), Age=NbtShort(min(32767, entity.age_ticks)),
                   PickupDelay=NbtShort(entity.pickup_delay), Item={"id": stack.item_id, "count": stack.count})
    elif entity.kind == "arrow":
        tag.update(life=NbtShort(entity.life), shake=NbtByte(entity.shake), inGround=_flag(entity.in_ground),
                   pickup=NbtByte(entity.pickup), damage=NbtDouble(entity.base_damage), crit=_flag(entity.critical),
                   PierceLevel=NbtByte(0), SoundEvent="minecraft:entity.arrow.hit",
                   Fire=NbtShort(entity.fire_ticks), HasBeenShot=_flag(entity.shot),
                   item=mob_equipment.item_to_nbt(entity.item))
        if entity.weapon is not None:
            tag["weapon"] = mob_equipment.item_to_nbt(entity.weapon)
        if entity.left_owner:
            tag["LeftOwner"] = _flag(True)
        owner = getattr(entity.owner, "uuid_value", None) or getattr(entity.owner, "uuid", None)
        if owner is not None:
            tag["Owner"] = uuid_to_nbt(uuid.UUID(str(owner)))
    elif entity.kind == "tnt":
        tag["fuse"] = NbtShort(int(entity.metadata.get("fuse", 80)))
    elif entity.kind == "orb":
        tag["Value"] = NbtShort(int(entity.metadata.get("count", 1)))
    return tag


def save_player(conn) -> dict:
    from .storage import player_state_to_nbt
    state = {key: getattr(conn, key) for key in (
        "username", "x", "y", "z", "yaw", "pitch", "health", "food", "saturation", "exhaustion",
        "food_tick_timer", "absorption", "experience_total",
        "experience_level", "experience_progress", "gamemode", "on_ground", "air_supply", "fire_ticks", "freeze_ticks",
        "personal_spawn", "shoulders") if hasattr(conn, key)}
    state["selected_slot"] = conn.selected_hotbar_slot
    state["flying"] = bool(getattr(conn, "flying", False))
    if conn.inventory_obj is not None:
        state["inventory"] = conn.inventory_obj.serialize_full()
    tag = player_state_to_nbt(state)
    try:
        tag["UUID"] = uuid_to_nbt(uuid.UUID(str(conn.uuid)))
    except ValueError:
        pass
    return tag


def save_mob(mob, tag: dict) -> dict:
    kept = _KEPT_ALL | _KEPT.get(mob.mob_type, {})
    for key, default in kept.items():
        value = mob.kept_nbt.get(key, default)
        if value is not None:
            tag[key] = copy(value)
    mob_equipment.save(mob, tag)
    tag["Fire"] = NbtShort(max(-32768, min(32767, mob.fire_ticks)))
    tag["OnGround"] = _flag(mob.on_ground)
    tag["Invulnerable"] = _flag(mob.invulnerable)
    tag["UUID"] = uuid_to_nbt(mob.uuid_value)
    if mob.custom_name:
        tag["CustomName"] = mob.custom_name
    for key, name in _FLAGS.items():
        if getattr(mob, name):
            tag[key] = _flag(True)
    tags = getattr(mob, "_tags", None)
    if tags:
        tag["Tags"] = sorted(tags)
    tag["Health"] = NbtFloat(mob.health)
    tag["HurtTime"] = NbtShort(max(0, mob.invulnerable_ticks - 10))
    tag["DeathTime"] = NbtShort(mob.death_time)
    tag["AbsorptionAmount"] = NbtFloat(mob.absorption)
    tag["attributes"] = mob.attributes.save()
    effects = getattr(mob, "effects", None)
    if effects is not None and len(effects):
        tag["active_effects"] = [_effect_to_nbt(e) for e in effects.all()]
    tag["PersistenceRequired"] = _flag(mob.persistent)
    if not mob.ai_enabled:
        tag["NoAI"] = _flag(True)
    if mob.animal is not None:
        tag.update(Age=mob.age, ForcedAge=mob.forced_age, InLove=mob.in_love)
        if mob.love_cause is not None:
            tag["LoveCause"] = uuid_to_nbt(mob.love_cause)
    if mob.mob_type in ZOMBIES:
        tag["IsBaby"] = _flag(mob.baby_zombie)
    if mob.mob_type == "slime":
        tag["Size"] = mob.size - 1
    if mob.mob_type == "chicken":
        tag["EggLayTime"] = mob.egg_time
    if mob.mob_type == "rabbit":
        tag.update(RabbitType=COATS[mob.coat], MoreCarrotTicks=mob.more_carrots)
    if mob.mob_type == "parrot":
        if mob.owner is not None:
            tag["Owner"] = uuid_to_nbt(mob.owner)
        tag.update(Sitting=_flag(mob.sitting), Variant=mob.coat)
    if mob.mob_type == "ocelot":
        tag["Trusting"] = _flag(mob.cat.trusting)
    if mob.mob_type in ("wolf", "cat"):
        if mob.owner is not None:
            tag["Owner"] = uuid_to_nbt(mob.owner)
        tag.update(Sitting=_flag(mob.sitting), CollarColor=NbtByte(_DYES.index(mob.collar)),
                   variant="minecraft:" + mob.coat)
    if mob.mob_type in ("wolf", "polar_bear"):      # NeutralMob
        tag["AngerTime"] = mob.anger_ticks
        if mob.angry_at is not None:
            tag["AngryAt"] = uuid_to_nbt(mob.angry_at)
    if mob.mob_type == "mooshroom":
        mooshroom.save(mob, tag)
    if mob.goat is not None:
        goat.save(mob, tag)
    if mob.fox is not None:
        fox.save(mob, tag)
    if mob.panda is not None:
        panda.save(mob, tag)
    if mob.saddlebags is not None:
        horse.save(mob, tag)
    if mob.mob_type == "sheep":
        tag["Sheared"] = _flag(mob.sheared)
        tag["Color"] = NbtByte(_DYES.index(mob.color))
    return tag


def load_mob(mob, tag: dict) -> None:
    """Entity.load. Every field that is missing goes back to its default, except the ones vanilla checks for."""
    position, motion, rotation = (_numbers(tag.get(k), n) for k, n in (("Pos", 3), ("Motion", 3), ("Rotation", 2)))
    if not all(math.isfinite(v) for v in position + rotation):
        raise ValueError("invalid position or rotation")
    mob.vx, mob.vy, mob.vz = (0.0 if not abs(v) <= 10.0 else v for v in motion)
    mob.x, mob.z = (max(-3.0000512e7, min(3.0000512e7, position[i])) for i in (0, 2))
    mob.y = max(-2.0e7, min(2.0e7, position[1]))
    mob.yaw, mob.pitch = rotation[0], max(-90.0, min(90.0, rotation[1]))
    mob.fire_ticks = _as_type(tag.get("Fire"), 0)
    mob.on_ground = bool(number(tag.get("OnGround")))
    mob.invulnerable = bool(number(tag.get("Invulnerable")))
    wanted = uuid_from_nbt(tag.get("UUID"))
    if wanted is not None:
        mob.uuid_value = wanted
    if isinstance(tag.get("CustomName"), str):
        mob.custom_name = tag["CustomName"]
    for key, name in _FLAGS.items():
        setattr(mob, name, bool(number(tag.get(key))))
    if isinstance(tag.get("Tags"), list):
        mob._tags = {t for t in tag["Tags"][:1024] if isinstance(t, str)}

    for key, default in (_KEPT_ALL | _KEPT.get(mob.mob_type, {})).items():
        value = tag.get(key)
        if value is None or (default is not None and not _alike(value, default)):
            mob.kept_nbt.pop(key, None)
        elif isinstance(default, (NbtByte, NbtShort, NbtFloat, int)):
            mob.kept_nbt[key] = _as_type(value, default)
        else:
            mob.kept_nbt[key] = copy(value)
    mob_equipment.load(mob, tag)

    if mob.mob_type == "slime":
        set_size(mob, _as_type(tag.get("Size"), 0) + 1, False)

    # LivingEntity: the attributes first, they limit the health
    if isinstance(tag.get("attributes"), list):
        mob.attributes.load(tag["attributes"])
    mob.absorption = max(0.0, min(mob.attributes.value("generic.max_absorption"),
                                  float(number(tag.get("AbsorptionAmount")))))
    if isinstance(tag.get("active_effects"), list):
        from .effects import EffectContainer
        mob.effects = EffectContainer()
        for entry in tag["active_effects"]:
            effect = _effect_from_nbt(entry)
            if effect is not None:
                mob.effects._effects[effect.effect] = effect
    if is_number(tag.get("Health")):
        mob.set_health(float(number(tag["Health"])))
    hurt = int(number(tag.get("HurtTime")))
    if hurt != max(0, mob.invulnerable_ticks - 10):
        mob.invulnerable_ticks = hurt + 10 if hurt > 0 else 0
    mob.death_time = int(number(tag.get("DeathTime")))
    mob.persistent = bool(number(tag.get("PersistenceRequired")))
    mob.ai_enabled = not number(tag.get("NoAI"))
    if mob.animal is not None:
        from .animals import set_age
        set_age(mob, _as_type(tag.get("Age"), 0))
        mob.forced_age, mob.in_love = _as_type(tag.get("ForcedAge"), 0), _as_type(tag.get("InLove"), 0)
        mob.love_cause = uuid_from_nbt(tag.get("LoveCause"))
    if mob.mob_type in ZOMBIES:
        set_baby(mob, bool(number(tag.get("IsBaby"))))
    if mob.mob_type == "chicken" and is_number(tag.get("EggLayTime")):
        mob.egg_time = _as_type(tag["EggLayTime"], 0)
    if mob.mob_type == "rabbit":
        number_of = int(number(tag.get("RabbitType")))
        mob.coat = next((coat for coat, n in COATS.items() if n == number_of), "brown")
        mob.more_carrots = _as_type(tag.get("MoreCarrotTicks"), 0)
    if mob.mob_type == "parrot":
        mob.owner = uuid_from_nbt(tag.get("Owner"))
        mob.tame, mob.sitting = mob.owner is not None, bool(number(tag.get("Sitting")))
        mob.sits = mob.sitting
        mob.coat = max(0, min(4, int(number(tag.get("Variant")))))
    if mob.mob_type == "ocelot":
        mob.cat.trusting = bool(number(tag.get("Trusting")))
    if mob.mob_type in ("wolf", "cat"):
        owner = uuid_from_nbt(tag.get("Owner"))
        if owner is not None:
            mob.owner, mob.tame = owner, True
        mob.sitting = mob.sits = bool(number(tag.get("Sitting")))
        coat = str(tag.get("variant", "")).removeprefix("minecraft:")
        mob.coat = coat if coat in (WOLF_COATS if mob.mob_type == "wolf" else CAT_COATS) else mob.coat
        if is_number(tag.get("CollarColor")):
            color = int(number(tag["CollarColor"]))
            mob.collar = _DYES[color] if 0 <= color < 16 else "white"
    if mob.mob_type in ("wolf", "polar_bear"):
        mob.anger_ticks, mob.angry_at = _as_type(tag.get("AngerTime"), 0), uuid_from_nbt(tag.get("AngryAt"))
    if mob.mob_type == "mooshroom":
        mooshroom.load(mob, tag)
    if mob.goat is not None:
        goat.load(mob, tag)
    if mob.fox is not None:
        fox.load(mob, tag)
    if mob.panda is not None:
        panda.load(mob, tag)
    if mob.saddlebags is not None:
        horse.load(mob, tag)
    if mob.mob_type == "sheep":
        mob.sheared = bool(number(tag.get("Sheared")))
        color = int(number(tag.get("Color")))
        mob.color = _DYES[color] if 0 <= color < 16 else "white"


def _numbers(value, count: int) -> list[float]:
    values = [float(number(v)) for v in value[:count]] if isinstance(value, list) else []
    return values + [0.0] * (count - len(values))


def _alike(value, default) -> bool:
    return is_number(value) if is_number(default) else type(value) is type(default)


def _as_type(value, default):
    plain = number(value)
    if isinstance(default, NbtFloat):
        return NbtFloat(float(plain))
    bits = {NbtByte: 8, NbtShort: 16}.get(type(default), 32)
    whole = (int(plain) + (1 << bits - 1)) % (1 << bits) - (1 << bits - 1)
    return whole if bits == 32 else type(default)(whole)


def _effect_to_nbt(effect) -> dict:
    """MobEffectInstance.CODEC"""
    tag = {"id": "minecraft:" + effect.effect}
    if effect.amplifier:
        tag["amplifier"] = NbtByte(effect.amplifier)
    if effect.duration:
        tag["duration"] = effect.duration
    if effect.ambient:
        tag["ambient"] = _flag(True)
    if not effect.show_particles:
        tag["show_particles"] = _flag(False)
    tag["show_icon"] = _flag(effect.show_icon)
    if effect.hidden is not None:
        tag["hidden_effect"] = _effect_to_nbt(effect.hidden)
        del tag["hidden_effect"]["id"]
    return tag


def _effect_from_nbt(tag, name: str | None = None):
    from .effects import EFFECT_IDS, EffectInstance
    if not isinstance(tag, dict):
        return None
    name = name or str(tag.get("id", "")).split(":")[-1]
    if name not in EFFECT_IDS:
        return None
    particles = bool(number(tag.get("show_particles", 1)))
    hidden = tag.get("hidden_effect")
    return EffectInstance(name, int(number(tag.get("amplifier"))) & 255, int(number(tag.get("duration"))),
                          bool(number(tag.get("ambient"))), particles,
                          bool(number(tag["show_icon"])) if "show_icon" in tag else particles,
                          _effect_from_nbt(hidden, name) if hidden is not None else None)


def name_component(mob):
    """The text component of CustomName (a JSON string in 1.21.1), or None."""
    if not mob.custom_name:
        return None
    try:
        return json.loads(mob.custom_name)
    except ValueError:
        return {"text": mob.custom_name}


def display_name(mob):
    """Entity.getDisplayName without teams: the custom name or the name of the type."""
    name = getattr(mob, "metadata", {}).get("mob_type") or getattr(mob, "kind", "entity")
    custom = name_component(mob) if getattr(mob, "custom_name", None) else None
    return custom or {"translate": f"entity.minecraft.{name}", "fallback": str(name)}
