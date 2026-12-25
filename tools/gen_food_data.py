#!/usr/bin/env python3
"""
Generate world/data/foods.json: the food component of every vanilla Minecraft 1.21.1 item.

Source: the item report of the vanilla server jar:

    java -DbundlerMainClass=net.minecraft.data.Main -jar server.jar --reports
    python3 tools/gen_food_data.py generated/reports/items.json

Output: {"apple": the "minecraft:food" component without "minecraft:" in names and rounded to the
decimal value of the 32-bit float, ...}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "world" / "data" / "foods.json"


def short(name: str) -> str:
    return name.removeprefix("minecraft:")


def food(component: dict) -> dict:
    out = {"nutrition": component["nutrition"], "saturation": round(component["saturation"], 5)}
    if component.get("can_always_eat"):
        out["can_always_eat"] = True
    if "eat_seconds" in component:
        out["eat_seconds"] = round(component["eat_seconds"], 5)
    if "using_converts_to" in component:
        out["using_converts_to"] = short(component["using_converts_to"]["id"])
    if component.get("effects"):
        out["effects"] = [{"id": short(e["effect"]["id"]), "amplifier": e["effect"].get("amplifier", 0),
                           "duration": e["effect"]["duration"], "probability": round(e.get("probability", 1.0), 5)}
                          for e in component["effects"]]
    return out


def main() -> None:
    items = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    foods = {short(name): food(item["components"]["minecraft:food"])
             for name, item in items.items() if "minecraft:food" in item["components"]}
    lines = [f"{json.dumps(name)}: {json.dumps(value)}" for name, value in sorted(foods.items())]
    OUT.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    print(f"{OUT}: {len(foods)} foods")


if __name__ == "__main__":
    main()
