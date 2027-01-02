#!/usr/bin/env python3
"""
Generate world/data/path_types.json: the PathType of every block state (WalkNodeEvaluator.getPathTypeFromState).

Most of it follows from Block.isPathfindable, which many blocks override, so it is taken from the 1.21.1 server:

    java -cp "<server-1.21.1.jar>:<its libraries>" tools/DumpPathTypes.java > types.txt
    python3 tools/gen_path_types.py types.txt

The dump runs without a data pack, so what depends on block and fluid tags is added here, in the order of the method.

Output: {"source": ..., "types": [names], "blocks": {name: number | [number per state]}}.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from gen_face_sturdy import ROOT, _per_state

sys.path.insert(0, str(ROOT))

TYPES = ("blocked", "open", "walkable", "walkable_door", "trapdoor", "powder_snow", "danger_powder_snow", "fence", "lava",
         "water", "water_border", "rail", "unpassable_rail", "danger_fire", "damage_fire", "danger_other", "damage_other",
         "door_open", "door_wood_closed", "door_iron_closed", "breach", "leaves", "sticky_honey", "cocoa",
         "damage_cautious", "danger_trapdoor")


def generate(dump: list[int]) -> dict:
    from world.fluids import EMPTY, FLOWING_WATER, WATER, tables
    from world.random_ticks import _name_props, block_tag
    blocks = json.loads((ROOT / "world" / "blocks.json").read_text(encoding="utf-8"))
    total = max(b["maxStateId"] for b in blocks) + 1
    if len(dump) != total:
        raise SystemExit(f"dump has {len(dump)} states, blocks.json {total}")
    number, fluids = TYPES.index, tables()
    trapdoors, fire, campfires, fences = (block_tag("minecraft:" + tag) for tag in ("trapdoors", "fire", "campfires", "fences"))
    fences |= block_tag("minecraft:walls")
    # the types that getPathTypeFromState returns before it looks at the fluid
    first = {number(name) for name in ("trapdoor", "powder_snow", "damage_other", "sticky_honey", "cocoa", "damage_cautious")}
    out = {}
    for block in blocks:
        name, values = "minecraft:" + block["name"], []
        for state in range(block["minStateId"], block["maxStateId"] + 1):
            value, fluid = dump[state], fluids.type[state]
            wet = fluid in (WATER, FLOWING_WATER)
            if name in trapdoors:
                value = number("trapdoor")
            elif value in first:
                pass
            elif fluid != EMPTY and not wet:
                value = number("lava")
            elif name in fire or (name in campfires and _name_props(state)[1]["lit"] == "true"):
                value = number("damage_fire")
            elif name in fences:
                value = number("fence")
            elif value == number("open") and wet:
                value = number("water")
            values.append(value)
        out[block["name"]] = _per_state(values)
    return {"source": "minecraft 1.21.1 server, WalkNodeEvaluator.getPathTypeFromState (tools/DumpPathTypes.java)",
            "types": TYPES, "blocks": out}


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    line = next((line for line in text.splitlines() if "TYPES " in line), None)
    if line is None:
        raise SystemExit("no TYPES line")
    data = generate([int(v) for v in line.split("TYPES ")[1].split(",")])
    target = ROOT / "world" / "data" / "path_types.json"
    target.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {target} ({len(data['blocks'])} blocks)")


if __name__ == "__main__":
    main()
