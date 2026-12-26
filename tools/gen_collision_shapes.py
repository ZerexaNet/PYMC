#!/usr/bin/env python3
"""
Generate world/data/collision_shapes.json: the collision boxes of every block state.

Source: the same minecraft-data file as tools/gen_face_sturdy.py (``pc/1.20.5/blockCollisionShapes.json``, which
minecraft-data maps 1.21.1 to). Names and state counts are checked against world/blocks.json.

Output: {"shapes": [[[x0, y0, z0, x1, y1, z1], ...], ...], "blocks": {name: shape | [shape per state]}}.

    python3 tools/gen_collision_shapes.py [blockCollisionShapes.json | cache_dir]
"""

from __future__ import annotations

import json
import sys

from gen_face_sturdy import ROOT, _per_state, load_shapes


def _plain(value: float):
    return int(value) if value == int(value) else round(value, 6)


def generate(source: dict) -> dict:
    shapes, numbers, out = [], {}, {}
    for block in json.loads((ROOT / "world" / "blocks.json").read_text(encoding="utf-8")):
        name = block["name"]
        count = block["maxStateId"] - block["minStateId"] + 1
        ids = source["blocks"][name]           # KeyError: a block the shape data lacks
        ids = ids if isinstance(ids, list) else [ids] * count
        if len(ids) != count:
            raise SystemExit(f"{name}: {len(ids)} shapes for {count} states")
        used = []
        for i in ids:
            boxes = tuple(tuple(_plain(v) for v in box) for box in source["shapes"][str(i)])
            if boxes not in numbers:
                numbers[boxes] = len(shapes)
                shapes.append(boxes)
            used.append(numbers[boxes])
        out[name] = _per_state(used)
    return {"source": "minecraft-data pc/1.20.5 blockCollisionShapes", "shapes": shapes, "blocks": out}


def main() -> None:
    data = generate(load_shapes(sys.argv[1] if len(sys.argv) > 1 else None))
    target = ROOT / "world" / "data" / "collision_shapes.json"
    target.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {target} ({len(data['blocks'])} blocks, {len(data['shapes'])} shapes)")


if __name__ == "__main__":
    main()
