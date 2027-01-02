"""When an advancement criterion is met: the vanilla criteria triggers and their conditions (loot conditions,
entity, item, location and block predicates), read from world/data/advancements.json.

Game code calls ``fire(conn, trigger, ...)``. Only the triggers in ``_MATCHERS`` can happen in PyMC. A condition on
something PyMC does not have (structures, vehicles, ...) is never met.
"""

from __future__ import annotations

import math
from types import SimpleNamespace


class Unsupported(Exception):
    """The condition is about something PyMC does not have."""


def _short(name: str) -> str:
    return name.removeprefix("minecraft:")


def _in_range(limits, value: float) -> bool:
    if not isinstance(limits, dict):
        return value == limits
    return limits.get("min", -math.inf) <= value <= limits.get("max", math.inf)


def _check(predicate: dict, tests: dict) -> bool:
    """Every key of the predicate has to pass its test."""
    for key in predicate:
        if key not in tests:
            raise Unsupported(key)
    return all(tests[key](value) for key, value in predicate.items())


def _block(ctx, pos):
    from .chunk_io import STATE_ID_TO_BLOCK
    return STATE_ID_TO_BLOCK.get(ctx.server.get_block_at(*pos) or 0, ("minecraft:air", {}))


def _block_is(ctx, pos, predicate: dict) -> bool:
    name, props = _block(ctx, pos)
    return _check(predicate, {
        "blocks": lambda blocks: name in blocks,
        "state": lambda state: all(props.get(k) == v for k, v in state.items())})


def _smokey(ctx, pos) -> bool:
    """CampfireBlock.isSmokeyPos: a lit campfire up to 5 blocks below with nothing solid between."""
    from .entities import _is_solid

    def campfire(at) -> bool:
        name, props = _block(ctx, at)
        return name.endswith("campfire") and props.get("lit") == "true"
    for below in range(1, 6):
        at = (pos[0], pos[1] - below, pos[2])
        if campfire(at):
            return True
        if _is_solid(ctx.server.get_block_at(*at) or 0):
            return campfire((at[0], at[1] - 1, at[2]))
    return False


def biome_at(server, x: int, y: int, z: int) -> str | None:
    from .biomes import BIOME_ID_TO_NAME
    load = getattr(server.world_storage, "load_generated_chunk_with_biomes", None)
    chunk = load(x >> 4, z >> 4) if load is not None else None
    if chunk is None or chunk[1] is None:
        return None
    section = max(0, min(len(chunk[1]) - 1, (y + 64) >> 4))
    index = max(0, min(15, y + 64 - section * 16)) >> 2
    return BIOME_ID_TO_NAME.get(chunk[1][section][index * 16 + ((z >> 2) & 3) * 4 + ((x >> 2) & 3)])


def _location_is(ctx, point, predicate: dict) -> bool:
    pos = tuple(math.floor(v) for v in point)

    def biomes(wanted) -> bool:
        if pos not in ctx.biomes:
            ctx.biomes[pos] = biome_at(ctx.server, *pos)
        return ctx.biomes[pos] in ([wanted] if isinstance(wanted, str) else wanted)
    return _check(predicate, {
        "dimension": lambda wanted: wanted == "minecraft:overworld",
        "position": lambda limits: all(_in_range(r, point["xyz".index(axis)]) for axis, r in limits.items()),
        "block": lambda block: _block_is(ctx, pos, block),
        "biomes": biomes,
        "smokey": lambda wanted: _smokey(ctx, pos) == wanted})


def _item_is(stack, predicate: dict) -> bool:
    if stack is None or stack.is_empty:
        return False

    def sub_predicates(wanted) -> bool:
        if set(wanted) != {"minecraft:jukebox_playable"}:
            raise Unsupported("predicates")
        return _short(stack.item_id).startswith("music_disc_")
    return _check(predicate, {"items": lambda items: stack.item_id in items,
                              "count": lambda limits: _in_range(limits, stack.count),
                              "predicates": sub_predicates})


_ARMOR = {"head": 5, "chest": 6, "legs": 7, "feet": 8}          # window slots of the player inventory


def _entity_is(ctx, entity, predicate: dict) -> bool:
    def distance(limits) -> bool:
        dx, dy, dz = (getattr(entity, a) - getattr(ctx.conn, a) for a in "xyz")
        values = {"x": abs(dx), "y": abs(dy), "z": abs(dz), "horizontal": math.hypot(dx, dz),
                  "absolute": math.sqrt(dx * dx + dy * dy + dz * dz)}
        return all(_in_range(r, values[axis]) for axis, r in limits.items())

    def equipment(wanted) -> bool:
        if not hasattr(entity, "inventory_obj") or not set(wanted) <= set(_ARMOR):
            raise Unsupported("equipment")
        return all(_item_is(_armor(entity, slot), item) for slot, item in wanted.items())

    def kind(wanted) -> bool:
        name = "player" if hasattr(entity, "inventory_obj") else (
            getattr(entity, "mob_type", None) or getattr(entity, "variant", None) or entity.kind)
        return "minecraft:" + _short(name) in wanted
    point = (entity.x, entity.y, entity.z)

    def own(wanted) -> bool:                        # EntitySubPredicate
        if set(wanted) != {"type", "variant"} or wanted["type"] not in ("minecraft:wolf", "minecraft:cat"):
            raise Unsupported("type_specific")
        return ("minecraft:" + str(getattr(entity, "mob_type", None)) == wanted["type"]
                and "minecraft:" + entity.coat == wanted["variant"])
    return _check(predicate, {
        "type": kind, "type_specific": own, "distance": distance, "equipment": equipment,
        "location": lambda location: _location_is(ctx, point, location),
        # Entity.getOnPos: 1.0E-5 below the feet
        "stepping_on": lambda location: bool(getattr(entity, "on_ground", False))
        and _location_is(ctx, (point[0], point[1] - 1.0e-5, point[2]), location)})


def _armor(conn, slot: str):
    from handlers.play import _player_window_slot_to_inventory
    index = _player_window_slot_to_inventory(_ARMOR[slot])
    return conn.inventory_obj.get_slot(index) if index is not None else None


def _holds(ctx, conditions, entity=None, pos=None) -> bool:
    """A list of loot conditions; ``entity`` is "this", ``pos`` the origin."""
    def one(condition: dict) -> bool:
        kind = _short(condition["condition"])
        if kind == "entity_properties" and condition.get("entity") == "this" and entity is not None:
            return _entity_is(ctx, entity, condition.get("predicate", {}))
        if kind == "location_check" and pos is not None:
            at = tuple(pos[i] + condition.get("offset" + axis, 0) for i, axis in enumerate("XYZ"))
            return _location_is(ctx, at, condition.get("predicate", {}))
        if kind == "block_state_property" and pos is not None:
            return _block_is(ctx, pos, {"blocks": [condition["block"]], "state": condition.get("properties", {})})
        if kind == "match_tool":
            return _item_is(ctx.item, condition.get("predicate", {}))
        if kind == "any_of":
            return any(one(term) for term in condition["terms"])
        if kind == "all_of":
            return all(one(term) for term in condition["terms"])
        if kind == "inverted":
            return not one(condition["term"])
        raise Unsupported(kind)
    return all(one(condition) for condition in conditions)


# ------------------------------------------------------------------ triggers

def _item(ctx, c) -> bool:
    return "item" not in c or _item_is(ctx.item, c["item"])


def _damage_is(ctx, predicate: dict) -> bool:
    """DamageSourcePredicate: ``damage`` is the damage type, ``direct`` what hit"""
    from .food import damage_tag
    return _check(predicate, {
        "tags": lambda tags: all(("minecraft:" + ctx.damage in damage_tag(_short(t["id"]))) == t["expected"] for t in tags),
        "direct_entity": lambda wanted: ctx.direct is not None and _entity_is(ctx, ctx.direct, wanted)})


def _entity(ctx, c) -> bool:
    return ("entity" not in c or _holds(ctx, c["entity"], ctx.entity)) and (
        "killing_blow" not in c or _damage_is(ctx, c["killing_blow"]))


def _hurt_entity(ctx, c) -> bool:
    damage = c.get("damage", {})
    return _entity(ctx, c) and _check(damage, {"type": lambda wanted: _damage_is(ctx, wanted)})


def _target(ctx, c) -> bool:
    return (_in_range(c.get("signal_strength", {}), ctx.strength)
            and ("projectile" not in c or _holds(ctx, c["projectile"], ctx.entity)))


def _location(ctx, c) -> bool:
    return "location" not in c or _holds(ctx, c["location"], pos=ctx.pos)


def _inventory(ctx, c) -> bool:
    return all(any(_item_is(stack, wanted) for stack in ctx.stacks) for wanted in c.get("items", ()))


def _effects(ctx, c) -> bool:
    if "source" in c:
        raise Unsupported("source")
    return all(ctx.effects.get(_short(name)) is not None for name in c.get("effects", {}))


def _fall(ctx, c) -> bool:
    fallen = {axis: abs(ctx.start[i] - (ctx.conn.x, ctx.conn.y, ctx.conn.z)[i]) for i, axis in enumerate("xyz")}
    return _location_is(ctx, ctx.start, c.get("start_position", {})) \
        and all(_in_range(limits, fallen[axis]) for axis, limits in c.get("distance", {}).items())


def _bred(ctx, c) -> bool:
    """BredAnimalsTrigger: the parents match in either order."""
    def one(name, entity) -> bool:
        return name not in c or _holds(ctx, c[name], entity)
    return one("child", ctx.child) and (one("parent", ctx.entity) and one("partner", ctx.partner)
                                        or one("parent", ctx.partner) and one("partner", ctx.entity))


def _always(ctx, c) -> bool:
    return True


_MATCHERS = {
    "inventory_changed": _inventory,
    "location": _always,                            # only the player condition
    "player_killed_entity": _entity,
    "entity_killed_player": _entity,
    "player_hurt_entity": _hurt_entity,
    "target_hit": _target,
    "consume_item": _item,
    "placed_block": _location,
    "item_used_on_block": _location,
    "construct_beacon": lambda ctx, c: _in_range(c.get("level", {}), ctx.level),
    "enchanted_item": _always,
    "brewed_potion": _always,
    "recipe_crafted": lambda ctx, c: "ingredients" not in c and ctx.recipe == c["recipe_id"],
    "crafter_recipe_crafted": lambda ctx, c: "ingredients" not in c and ctx.recipe == c["recipe_id"],
    "effects_changed": _effects,
    "fall_from_height": _fall,
    "bred_animals": _bred,
    "tame_animal": _entity,
    "avoid_vibration": _always,
}
_index: dict[str, list] = {}


def _criteria(trigger: str) -> list:
    if not _index:
        from .advancements import ADVANCEMENTS
        for name in _MATCHERS:
            _index[name] = []
        for adv in ADVANCEMENTS:
            for criterion, (kind, conditions) in adv.criteria.items():
                if kind in _index:
                    _index[kind].append((adv, criterion, conditions))
    return _index[trigger]


def fire(conn, trigger: str, server=None, **values) -> None:
    """SimpleCriterionTrigger.trigger. Safe in synchronous game code; the client is told on the next tick.

    Values: item (ItemStack), entity, pos (block), stacks, level, recipe, effects, start (point), partner and child,
    damage (damage type), direct (the entity that hit), strength."""
    progress = getattr(conn, "advancement_progress", None)
    if progress is None or getattr(conn, "gamemode", "") == "spectator":
        return
    from .advancements import award, is_done
    ctx = SimpleNamespace(conn=conn, server=server or getattr(conn, "server", None), biomes={},
                          **{"item": None, "entity": None, "pos": None, "damage": "", "direct": None} | values)
    matcher = _MATCHERS[trigger]
    for entry in tuple(_criteria(trigger)):
        adv, criterion, conditions = entry
        have = progress.get(adv.key, {})
        if criterion in have or (have and is_done(adv, have)):
            continue
        try:
            met = matcher(ctx, conditions) and _holds(ctx, conditions.get("player", ()), conn)
        except Unsupported:
            _criteria(trigger).remove(entry)
            continue
        if met:
            award(conn, adv.key, criterion)
