# ============================================================
# PyMC - block breaking speed (vanilla formula, minecraft.wiki "Breaking")
#
#   speed    = tool tier speed when the tool is right for the block, else 1
#              (+ efficiency level^2 + 1 when speed > 1, x (1 + 0.2 x haste level))
#   progress = speed / hardness / (30 if the tool can harvest the block else 100)
#
# progress >= 1 breaks the block at once (the client only sends "start digging").
# Otherwise the server accepts "finished digging" when progress x (ticks + 1) >= 0.7,
# as vanilla does. Things the server does not track (water, not on ground, mining
# fatigue) are left out, which only ever makes the check more lenient.
# ============================================================

from __future__ import annotations

import json
from functools import lru_cache

TIER_SPEED = {"wooden": 2.0, "stone": 4.0, "iron": 6.0, "diamond": 8.0,
              "netherite": 9.0, "golden": 12.0}
TOOL_KINDS = ("pickaxe", "axe", "shovel", "hoe", "sword")
FINISH_THRESHOLD = 0.7
TICK_SECONDS = 0.05


@lru_cache(maxsize=1)
def _block_data() -> dict:
    from .chunk_io import _find_blocks_json
    with open(_find_blocks_json(), "r", encoding="utf-8") as f:
        return {"minecraft:" + b["name"]: b for b in json.load(f)}


def _tool(item_id: str | None) -> tuple[str | None, float]:
    """(tool kind, tier speed) of a held item; (None, 1) for anything else."""
    if not item_id:
        return None, 1.0
    name = item_id.removeprefix("minecraft:")
    if name == "shears":
        return "shears", 1.0
    for kind in TOOL_KINDS:
        if name.endswith("_" + kind):
            return kind, TIER_SPEED.get(name[: -len(kind) - 1], 1.0)
    return None, 1.0


def _tool_speed(block_name: str, block: dict, kind: str | None, tier: float) -> float:
    material = str(block.get("material", ""))
    short = block_name.removeprefix("minecraft:")
    if kind == "sword":
        return 15.0 if short == "cobweb" else 1.5
    if kind == "shears":
        if short == "cobweb" or short.endswith("leaves"):
            return 15.0
        if short.endswith("wool"):
            return 5.0
        return 2.0 if short in ("vine", "glow_lichen") else 1.0
    if kind is None:
        return 1.0
    right = f"mineable/{kind}" in material or (kind == "pickaxe" and material.startswith("incorrect_for_"))
    return tier if right else 1.0


FATIGUE = (1.0, 0.3, 0.09, 0.0027, 0.00081)     # vanilla: by mining fatigue level


def destroy_progress(block_name: str, held=None, haste_level: int = 0, fatigue_level: int = 0) -> float:
    """Fraction of the block broken per tick (>= 1 means instant); 0 for unbreakable blocks."""
    block = _block_data().get(block_name)
    if block is None:
        return 1.0
    hardness = float(block.get("hardness") or 0.0)
    if hardness < 0:
        return 0.0
    if hardness == 0:
        return 1.0
    item_id = getattr(held, "item_id", None) if held is not None and not getattr(held, "is_empty", True) else None
    kind, tier = _tool(item_id)
    speed = _tool_speed(block_name, block, kind, tier)
    if speed > 1.0 and held is not None:
        from .item_properties import get_enchantment_level
        efficiency = get_enchantment_level(held, "efficiency")
        if efficiency > 0:
            speed += efficiency * efficiency + 1
    if haste_level > 0:
        speed *= 1.0 + 0.2 * haste_level
    if fatigue_level > 0:
        speed *= FATIGUE[min(fatigue_level, 4)]
    harvest = block.get("harvestTools")
    can_harvest = not harvest
    if not can_harvest and item_id is not None:
        from .inventory import item_name_to_protocol_id
        can_harvest = str(item_name_to_protocol_id(item_id)) in harvest
    return speed / hardness / (30.0 if can_harvest else 100.0)


def finish_allowed(progress: float, elapsed_seconds: float) -> bool:
    """Vanilla's check when the client reports it finished digging."""
    if progress >= 1.0:
        return True
    ticks = max(0.0, elapsed_seconds) / TICK_SECONDS
    return progress * (ticks + 1.0) >= FINISH_THRESHOLD
