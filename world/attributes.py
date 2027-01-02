"""Entity attributes (vanilla 1.21.1 Attributes, AttributeInstance, AttributeMap)."""

from __future__ import annotations

from protocol.nbt import NbtDouble

from .snbt import number

# registration order = registry id: name -> (default, minimum, maximum, sent to the client)
ATTRIBUTES = {
    "generic.armor": (0.0, 0.0, 30.0, True),
    "generic.armor_toughness": (0.0, 0.0, 20.0, True),
    "generic.attack_damage": (2.0, 0.0, 2048.0, False),
    "generic.attack_knockback": (0.0, 0.0, 5.0, False),
    "generic.attack_speed": (4.0, 0.0, 1024.0, True),
    "player.block_break_speed": (1.0, 0.0, 1024.0, True),
    "player.block_interaction_range": (4.5, 0.0, 64.0, True),
    "generic.burning_time": (1.0, 0.0, 1024.0, True),
    "generic.explosion_knockback_resistance": (0.0, 0.0, 1.0, True),
    "player.entity_interaction_range": (3.0, 0.0, 64.0, True),
    "generic.fall_damage_multiplier": (1.0, 0.0, 100.0, True),
    "generic.flying_speed": (0.4, 0.0, 1024.0, True),
    "generic.follow_range": (32.0, 0.0, 2048.0, False),
    "generic.gravity": (0.08, -1.0, 1.0, True),
    "generic.jump_strength": (0.41999998688697815, 0.0, 32.0, True),
    "generic.knockback_resistance": (0.0, 0.0, 1.0, False),
    "generic.luck": (0.0, -1024.0, 1024.0, True),
    "generic.max_absorption": (0.0, 0.0, 2048.0, True),
    "generic.max_health": (20.0, 1.0, 1024.0, True),
    "player.mining_efficiency": (0.0, 0.0, 1024.0, True),
    "generic.movement_efficiency": (0.0, 0.0, 1.0, True),
    "generic.movement_speed": (0.7, 0.0, 1024.0, True),
    "generic.oxygen_bonus": (0.0, 0.0, 1024.0, True),
    "generic.safe_fall_distance": (3.0, -1024.0, 1024.0, True),
    "generic.scale": (1.0, 0.0625, 16.0, True),
    "player.sneaking_speed": (0.3, 0.0, 1.0, True),
    "zombie.spawn_reinforcements": (0.0, 0.0, 1.0, False),
    "generic.step_height": (0.6, 0.0, 10.0, True),
    "player.submerged_mining_speed": (0.2, 0.0, 20.0, True),
    "player.sweeping_damage_ratio": (0.0, 0.0, 1.0, True),
    "generic.water_movement_efficiency": (0.0, 0.0, 1.0, True),
}
IDS = {name: i for i, name in enumerate(ATTRIBUTES)}
OPERATIONS = ("add_value", "add_multiplied_base", "add_multiplied_total")

# LivingEntity.createLivingAttributes + Mob.createMobAttributes; None: the attribute's own default
_MOB = dict.fromkeys(("generic.max_health", "generic.knockback_resistance", "generic.movement_speed", "generic.armor",
                      "generic.armor_toughness", "generic.max_absorption", "generic.step_height", "generic.scale",
                      "generic.gravity", "generic.safe_fall_distance", "generic.fall_damage_multiplier",
                      "generic.jump_strength", "generic.oxygen_bonus", "generic.burning_time",
                      "generic.explosion_knockback_resistance", "generic.water_movement_efficiency",
                      "generic.movement_efficiency", "generic.attack_knockback")) | {"generic.follow_range": 16.0}
_MONSTER = _MOB | {"generic.attack_damage": None}
SUPPLIERS = {
    "pig": _MOB | {"generic.max_health": 10.0, "generic.movement_speed": 0.25},
    "cow": _MOB | {"generic.max_health": 10.0, "generic.movement_speed": 0.20000000298023224},
    "sheep": _MOB | {"generic.max_health": 8.0, "generic.movement_speed": 0.23000000417232513},
    "chicken": _MOB | {"generic.max_health": 4.0, "generic.movement_speed": 0.25},
    "zombie": _MONSTER | {"generic.follow_range": 35.0, "generic.movement_speed": 0.23000000417232513,
                          "generic.attack_damage": 3.0, "generic.armor": 2.0, "zombie.spawn_reinforcements": None},
    "skeleton": _MONSTER | {"generic.movement_speed": 0.25},
    "creeper": _MONSTER | {"generic.movement_speed": 0.25},
    "spider": _MONSTER | {"generic.max_health": 16.0, "generic.movement_speed": 0.30000001192092896},
}
SUPPLIERS["slime"] = _MONSTER
SUPPLIERS["rabbit"] = _MOB | {"generic.max_health": 3.0, "generic.movement_speed": 0.30000001192092896,
                              "generic.attack_damage": 3.0}
SUPPLIERS["wolf"] = _MOB | {"generic.max_health": 8.0, "generic.movement_speed": 0.30000001192092896,
                            "generic.attack_damage": 4.0}
SUPPLIERS["mooshroom"] = SUPPLIERS["cow"]
SUPPLIERS["polar_bear"] = _MOB | {"generic.max_health": 30.0, "generic.movement_speed": 0.25,
                                  "generic.follow_range": 20.0, "generic.attack_damage": 6.0}
SUPPLIERS["goat"] = _MOB | {"generic.max_health": 10.0, "generic.movement_speed": 0.20000000298023224,
                            "generic.attack_damage": 2.0}
SUPPLIERS["fox"] = _MOB | {"generic.max_health": 10.0, "generic.movement_speed": 0.30000001192092896,
                           "generic.follow_range": 32.0, "generic.attack_damage": 2.0, "generic.safe_fall_distance": 5.0}
SUPPLIERS["cat"] = SUPPLIERS["ocelot"] = _MOB | {
    "generic.max_health": 10.0, "generic.movement_speed": 0.30000001192092896, "generic.attack_damage": 3.0}
SUPPLIERS["parrot"] = _MOB | {
    "generic.max_health": 6.0, "generic.movement_speed": 0.20000000298023224, "generic.flying_speed": 0.4000000059604645,
    "generic.attack_damage": 3.0}
SUPPLIERS["panda"] = _MOB | {"generic.movement_speed": 0.15000000596046448, "generic.attack_damage": 6.0}
SUPPLIERS["horse"] = _MOB | {"generic.jump_strength": 0.7, "generic.max_health": 53.0,
                             "generic.movement_speed": 0.22499999403953552, "generic.step_height": 1.0,
                             "generic.safe_fall_distance": 6.0, "generic.fall_damage_multiplier": 0.5}
SUPPLIERS["donkey"] = SUPPLIERS["mule"] = SUPPLIERS["horse"] | {"generic.movement_speed": 0.17499999701976776,
                                                                "generic.jump_strength": 0.5}
SUPPLIERS["enderman"] = _MONSTER | {"generic.max_health": 40.0, "generic.movement_speed": 0.30000001192092896,
                                    "generic.attack_damage": 7.0, "generic.follow_range": 64.0,
                                    "generic.step_height": 1.0}
SUPPLIERS["llama"] = SUPPLIERS["trader_llama"] = SUPPLIERS["donkey"] | {"generic.follow_range": 40.0}
SUPPLIERS["husk"] = SUPPLIERS["zombie_villager"] = SUPPLIERS["zombie"]
SUPPLIERS["stray"] = SUPPLIERS["skeleton"]
SUPPLIERS["bogged"] = SUPPLIERS["skeleton"] | {"generic.max_health": 16.0}


def attribute_name(text: str) -> str | None:
    """``minecraft:generic.max_health`` or ``generic.max_health`` -> the key of ATTRIBUTES."""
    name = str(text).removeprefix("minecraft:")
    return name if name in ATTRIBUTES else None


def _resource(text: str) -> str:
    return text if ":" in text else "minecraft:" + text


class AttributeInstance:
    def __init__(self, base: float):
        self.base = float(base)
        self.modifiers: dict[str, tuple[float, str]] = {}       # id -> (amount, operation)

    def value(self, name: str) -> float:
        def amounts(operation):
            return [amount for amount, op in self.modifiers.values() if op == operation]
        base = self.base + sum(amounts("add_value"))
        value = base + sum(base * amount for amount in amounts("add_multiplied_base"))
        for amount in amounts("add_multiplied_total"):
            value *= 1.0 + amount
        _, low, high, _ = ATTRIBUTES[name]
        return low if value != value else max(low, min(high, value))


class AttributeMap:
    """Like vanilla, only attributes that were changed have an entry; the others read the mob's defaults."""

    def __init__(self, mob_type: str, on_change=lambda: None):
        self.supplier = SUPPLIERS.get(mob_type, _MOB)
        self.instances: dict[str, AttributeInstance] = {}
        self.on_change = on_change

    def __contains__(self, name: str) -> bool:
        return name in self.supplier

    def default(self, name: str) -> float:
        value = self.supplier.get(name)
        return ATTRIBUTES[name][0] if value is None else value

    def base(self, name: str) -> float:
        found = self.instances.get(name)
        return self.default(name) if found is None else found.base

    def value(self, name: str) -> float:
        return (self.instances.get(name) or AttributeInstance(self.default(name))).value(name)

    def instance(self, name: str) -> AttributeInstance:
        return self.instances.setdefault(name, AttributeInstance(self.default(name)))

    def set_base(self, name: str, value: float) -> None:
        self.instance(name).base = float(value)
        self.on_change()

    def add_modifier(self, name: str, key: str, amount: float, operation: str) -> bool:
        modifiers = self.instance(name).modifiers
        if _resource(key) in modifiers:
            return False
        modifiers[_resource(key)] = (float(amount), operation)
        self.on_change()
        return True

    def remove_modifier(self, name: str, key: str) -> bool:
        found = self.instances.get(name)
        if found is None or found.modifiers.pop(_resource(key), None) is None:
            return False
        self.on_change()
        return True

    def modifier(self, name: str, key: str) -> float | None:
        found = self.instances.get(name)
        entry = found.modifiers.get(_resource(key)) if found is not None else None
        return None if entry is None else entry[0]

    def save(self) -> list:
        out = []
        for name, instance in self.instances.items():
            tag = {"id": "minecraft:" + name, "base": NbtDouble(instance.base)}
            if instance.modifiers:
                tag["modifiers"] = [{"id": key, "amount": NbtDouble(amount), "operation": operation}
                                    for key, (amount, operation) in instance.modifiers.items()]
            out.append(tag)
        return out

    def load(self, tags) -> None:
        for tag in tags if isinstance(tags, list) else ():
            name = attribute_name(tag.get("id", "")) if isinstance(tag, dict) else None
            if name is None or name not in self.supplier:
                continue
            instance = self.instance(name)
            instance.base = float(number(tag.get("base"), 0.0))
            modifiers = tag.get("modifiers")
            for entry in modifiers if isinstance(modifiers, list) else ():
                if (isinstance(entry, dict) and isinstance(entry.get("id"), str)
                        and entry.get("operation") in OPERATIONS and "amount" in entry):
                    instance.modifiers[_resource(entry["id"])] = (float(number(entry["amount"], 0.0)),
                                                                  entry["operation"])
        self.on_change()

    def packet(self, entity_id: int) -> bytes | None:
        """Update Attributes (ServerEntity.sendPairingData), or None when the client's defaults are right."""
        from protocol.data_types import write_double, write_string, write_varint
        shown = [(name, i) for name, i in self.instances.items() if ATTRIBUTES[name][3]]
        if not shown:
            return None
        out = bytearray(write_varint(entity_id) + write_varint(len(shown)))
        for name, instance in shown:
            out += write_varint(IDS[name]) + write_double(instance.base) + write_varint(len(instance.modifiers))
            for key, (amount, operation) in instance.modifiers.items():
                out += write_string(key) + write_double(amount) + write_varint(OPERATIONS.index(operation))
        return bytes(out)
