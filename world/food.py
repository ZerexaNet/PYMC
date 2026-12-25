# ============================================================
# PyMC - food and hunger (vanilla 1.21.1 FoodData, FoodProperties)
#
# The values of the 41 foods come from world/data/foods.json (tools/gen_food_data.py).
# A player (connection) has: food (0-20), saturation (0-food), exhaustion (0-40) and
# food_tick_timer. Every 4 points of exhaustion cost a point of saturation, or of food when
# no saturation is left. Eating itself (the time it takes, the item) is in
# handlers/play/item_use.py.
# ============================================================

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

MAX_FOOD = 20
MAX_EXHAUSTION = 40.0
EXHAUSTION_DROP = 4.0
EXHAUSTION_JUMP, EXHAUSTION_SPRINT_JUMP = 0.05, 0.2
EXHAUSTION_ATTACK, EXHAUSTION_MINE = 0.1, 0.005
EXHAUSTION_SWIM, EXHAUSTION_SPRINT = 0.01, 0.1          # per block
EXHAUSTION_HEAL = 6.0
HEALTH_TICKS, HEALTH_TICKS_SATURATED = 80, 10
MAX_STEP = 10.0             # a longer move in one packet is a teleport, not walking

# FlowerBlock: the suspicious stew effect of a flower (effect, ticks)
STEW_EFFECTS = {
    "dandelion": ("saturation", 7), "blue_orchid": ("saturation", 7), "torchflower": ("night_vision", 100),
    "poppy": ("night_vision", 100), "allium": ("fire_resistance", 80), "azure_bluet": ("blindness", 160),
    "red_tulip": ("weakness", 180), "orange_tulip": ("weakness", 180), "white_tulip": ("weakness", 180),
    "pink_tulip": ("weakness", 180), "oxeye_daisy": ("regeneration", 160), "cornflower": ("jump_boost", 120),
    "wither_rose": ("wither", 160), "lily_of_the_valley": ("poison", 240),
}


@lru_cache(maxsize=None)
def foods() -> dict[str, dict]:
    path = Path(__file__).resolve().parent / "data" / "foods.json"
    return json.loads(path.read_text(encoding="utf-8"))


def food_of(item_id: str) -> dict | None:
    """The food component of an item, or None."""
    return foods().get(item_id.removeprefix("minecraft:"))


def eat_ticks(food: dict) -> int:
    """FoodProperties.eatDurationTicks"""
    return int(food.get("eat_seconds", 1.6) * 20)


def stew_result(names) -> tuple[str, int] | None:
    """SuspiciousStewRecipe: a red and a brown mushroom, a bowl and a small flower in any order.
    Returns the effect of the flower."""
    present = sorted(name.removeprefix("minecraft:") for name in names if name and name != "minecraft:air")
    if len(present) != 4:
        return None
    for name in ("bowl", "brown_mushroom", "red_mushroom"):
        if name not in present:
            return None
        present.remove(name)
    return STEW_EFFECTS.get(present[0])


# ---------------------------------------------------------------- FoodData

def difficulty(server) -> str:
    return str(getattr(server, "config", {}).get("difficulty", "easy")).lower()


def _invulnerable(conn) -> bool:
    """Abilities.invulnerable"""
    return conn.gamemode in ("creative", "spectator")


def can_eat(conn, always: bool = False) -> bool:
    """Player.canEat"""
    return always or _invulnerable(conn) or conn.food < MAX_FOOD


def feed(conn, nutrition: int, saturation: float) -> None:
    """FoodData.add"""
    conn.food = max(0, min(MAX_FOOD, conn.food + nutrition))
    conn.saturation = max(0.0, min(float(conn.food), conn.saturation + saturation))


def add_exhaustion(conn, amount: float) -> None:
    """Player.causeFoodExhaustion"""
    if not _invulnerable(conn):
        conn.exhaustion = min(MAX_EXHAUSTION, getattr(conn, "exhaustion", 0.0) + amount)


def tick(conn, server) -> float:
    """
    FoodData.tick and the peaceful part of Player.aiStep, once per game tick.
    Heals the player directly; returns the starvation damage to deal now (0 or 1).
    """
    level = difficulty(server)
    conn.exhaustion = getattr(conn, "exhaustion", 0.0)
    timer = getattr(conn, "food_tick_timer", 0)
    limit = float(getattr(conn, "max_health", 20.0))
    regenerate = server.gamerules.get("naturalRegeneration", True)
    if level == "peaceful" and regenerate:
        age = conn.peaceful_ticks = getattr(conn, "peaceful_ticks", 0) + 1
        if age % 20 == 0:
            _heal(conn, 1.0, limit)
        if age % 10 == 0 and conn.food < MAX_FOOD:
            conn.food += 1

    if conn.exhaustion > EXHAUSTION_DROP:
        conn.exhaustion -= EXHAUSTION_DROP
        if conn.saturation > 0:
            conn.saturation = max(0.0, conn.saturation - 1.0)
        elif level != "peaceful":
            conn.food = max(0, conn.food - 1)

    hurt = 0 < conn.health < limit
    damage = 0.0
    if regenerate and hurt and conn.saturation > 0 and conn.food >= MAX_FOOD:
        timer += 1
        if timer >= HEALTH_TICKS_SATURATED:
            spent = min(conn.saturation, EXHAUSTION_HEAL)
            _heal(conn, spent / 6.0, limit)
            add_exhaustion(conn, spent)
            timer = 0
    elif regenerate and hurt and conn.food >= 18:
        timer += 1
        if timer >= HEALTH_TICKS:
            _heal(conn, 1.0, limit)
            add_exhaustion(conn, EXHAUSTION_HEAL)
            timer = 0
    elif conn.food <= 0:
        timer += 1
        if timer >= HEALTH_TICKS:
            if conn.health > 10.0 or level == "hard" or (conn.health > 1.0 and level == "normal"):
                damage = 1.0
            timer = 0
    else:
        timer = 0
    conn.food_tick_timer = timer
    return damage


def _heal(conn, amount: float, limit: float) -> None:
    if 0 < conn.health < limit:
        conn.health = min(limit, conn.health + amount)


# ---------------------------------------------------------------- what costs food

def jumped(conn) -> None:
    """Player.jumpFromGround"""
    add_exhaustion(conn, EXHAUSTION_SPRINT_JUMP if getattr(conn, "sprinting", False) else EXHAUSTION_JUMP)


@lru_cache(maxsize=None)
def _climbable() -> frozenset[int]:
    from .chunk_io import STATE_ID_TO_BLOCK
    from .random_ticks import block_tag
    names = block_tag("minecraft:climbable")
    return frozenset(state for state, (name, _) in STATE_ID_TO_BLOCK.items() if name in names)


def moved(conn, server, old: tuple[float, float, float]) -> None:
    """ServerPlayer.checkMovementStatistics: swimming and sprinting cost food, walking does not."""
    if _invulnerable(conn) or getattr(conn, "vehicle", None) is not None:
        return
    dx, dy, dz = conn.x - old[0], conn.y - old[1], conn.z - old[2]
    flat, full = dx * dx + dz * dz, dx * dx + dy * dy + dz * dz
    if full < 2.5e-5 or full > MAX_STEP * MAX_STEP:         # less than half a centimetre: rounded to 0
        return
    x, y, z = math.floor(conn.x), math.floor(conn.y), math.floor(conn.z)
    sprinting = getattr(conn, "sprinting", False)
    in_water = _is_water(server, x, y, z)
    eye = 1.27 if getattr(conn, "sneaking", False) else 1.62
    if getattr(conn, "swimming", False):                    # the eyes of a swimmer are low
        eye = 0.4
    eyes_in_water = _is_water(server, x, math.floor(conn.y + eye), z)
    conn.swimming = sprinting and in_water and (eyes_in_water or getattr(conn, "swimming", False))
    if conn.swimming or eyes_in_water:
        add_exhaustion(conn, EXHAUSTION_SWIM * _blocks(full))
    elif in_water:
        add_exhaustion(conn, EXHAUSTION_SWIM * _blocks(flat))
    elif sprinting and conn.on_ground and server.get_block_at(x, y, z) not in _climbable():
        add_exhaustion(conn, EXHAUSTION_SPRINT * _blocks(flat))


def _blocks(squared: float) -> float:
    """The distance in blocks, rounded to whole centimetres like the statistics."""
    return math.floor(math.sqrt(squared) * 100.0 + 0.5) * 0.01


def _is_water(server, x: int, y: int, z: int) -> bool:
    from .fluids import FLOWING_WATER, tables
    state = server.get_block_at(x, y, z)
    return bool(state) and 0 < tables().type[state] <= FLOWING_WATER


@lru_cache(maxsize=None)
def damage_exhaustion(damage_type: str) -> float:
    """DamageSource.getFoodExhaustion, from the damage type registry."""
    from protocol.gamedata import load_data
    entry = load_data("registries_767.json")["minecraft:damage_type"].get(damage_type)
    return round(float(entry["value"]["exhaustion"]["value"]), 5) if entry else 0.0


@lru_cache(maxsize=None)
def damage_tag(tag: str) -> frozenset[str]:
    from protocol.gamedata import load_data
    return frozenset(load_data("tags_767.json")["minecraft:damage_type"].get("minecraft:" + tag, ()))
