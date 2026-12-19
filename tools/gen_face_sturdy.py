#!/usr/bin/env python3
"""
Generate world/data/face_sturdy.json: for every block state, which of its six
faces is a full square (Block.isFaceSturdy with SupportType.FULL).

Source: PrismarineJS minecraft-data ``pc/1.20.5/blockCollisionShapes.json``
(the newest shape set; minecraft-data maps 1.21.1 to it). world/blocks.json is
that project's ``pc/1.21.1/blocks.json``, so block names and state counts match;
the script checks both.

A face is full when the collision boxes touching that side of the unit cube
cover the whole square. Vanilla uses the block's support shape, which is the
collision shape except where a block overrides getBlockSupportShape:
soul sand and mud have a lowered collision box but a full support shape.

Output: {"faces": [...], "blocks": {name: mask | [mask per state]}, "wall_tests": [...],
"wall_cover": {name: mask | [...]}}. Bit i of a "blocks" mask = faces[i] (Direction order:
down, up, north, south, west, east). Bit i of a "wall_cover" mask: wall test shape i
(post, north, south, west, east) lies inside the state's bottom face, which is what
WallBlock reads from the block above to choose tall sides and the post.

    python3 tools/gen_face_sturdy.py [blockCollisionShapes.json | cache_dir]
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ("https://raw.githubusercontent.com/PrismarineJS/minecraft-data/master/"
          "data/pc/1.20.5/blockCollisionShapes.json")
FACES = ("down", "up", "north", "south", "west", "east")
FULL_SUPPORT = {"soul_sand", "mud"}      # getBlockSupportShape() == Shapes.block()
EPS = 1e-6


def load_shapes(arg: str | None) -> dict:
    path = Path(arg) if arg else ROOT / "build" / "shape-cache"
    if not path.is_file():
        cached = path / "blockCollisionShapes.json"
        if not cached.exists():
            path.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(SOURCE, timeout=120) as response:
                cached.write_bytes(response.read())
        path = cached
    return json.loads(path.read_text(encoding="utf-8"))


def _covers(rects, area=(0.0, 0.0, 1.0, 1.0)) -> bool:
    """Whether rectangles (u0, v0, u1, v1) cover area (the unit square by default)."""
    clip_u = lambda v: min(max(v, area[0]), area[2])
    clip_v = lambda v: min(max(v, area[1]), area[3])
    us = sorted({area[0], area[2], *(clip_u(r[i]) for r in rects for i in (0, 2))})
    vs = sorted({area[1], area[3], *(clip_v(r[i]) for r in rects for i in (1, 3))})
    for u0, u1 in zip(us, us[1:]):
        for v0, v1 in zip(vs, vs[1:]):
            if u1 - u0 < EPS or v1 - v0 < EPS:
                continue
            cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
            if not any(r[0] <= cu <= r[2] and r[1] <= cv <= r[3] for r in rects):
                return False
    return True


def face_mask(boxes) -> int:
    """boxes: [x0, y0, z0, x1, y1, z1] lists."""
    sides = {
        "down": [(b[0], b[2], b[3], b[5]) for b in boxes if b[1] <= EPS],
        "up": [(b[0], b[2], b[3], b[5]) for b in boxes if b[4] >= 1 - EPS],
        "north": [(b[0], b[1], b[3], b[4]) for b in boxes if b[2] <= EPS],
        "south": [(b[0], b[1], b[3], b[4]) for b in boxes if b[5] >= 1 - EPS],
        "west": [(b[2], b[1], b[5], b[4]) for b in boxes if b[0] <= EPS],
        "east": [(b[2], b[1], b[5], b[4]) for b in boxes if b[3] >= 1 - EPS],
    }
    return sum(1 << i for i, face in enumerate(FACES) if sides[face] and _covers(sides[face]))


# WallBlock TEST_SHAPE_POST / _NORTH / _SOUTH / _WEST / _EAST, as (x0, z0, x1, z1)
WALL_TESTS = ((7, 7, 9, 9), (7, 0, 9, 9), (7, 7, 9, 16), (0, 7, 9, 9), (7, 7, 16, 9))


def wall_cover(boxes) -> int:
    """Bit i: WALL_TESTS[i] lies inside the shape's DOWN face (WallBlock.isCovered of the block above)."""
    bottom = [(b[0], b[2], b[3], b[5]) for b in boxes if b[1] <= EPS]
    return sum(1 << i for i, t in enumerate(WALL_TESTS)
               if bottom and _covers(bottom, tuple(v / 16 for v in t)))


def _per_state(values: list):
    return values[0] if len(set(values)) == 1 else values


def generate(shapes: dict) -> dict:
    blocks = json.loads((ROOT / "world" / "blocks.json").read_text(encoding="utf-8"))
    out, cover = {}, {}
    for block in blocks:
        name = block["name"]
        count = block["maxStateId"] - block["minStateId"] + 1
        if name in FULL_SUPPORT:
            out[name] = 63
            cover[name] = 31
            continue
        ids = shapes["blocks"][name]           # KeyError: a block the shape data lacks
        ids = ids if isinstance(ids, list) else [ids] * count
        if len(ids) != count:
            raise SystemExit(f"{name}: {len(ids)} shapes for {count} states")
        out[name] = _per_state([face_mask(shapes["shapes"][str(i)]) for i in ids])
        cover[name] = _per_state([wall_cover(shapes["shapes"][str(i)]) for i in ids])
    return {"source": "minecraft-data pc/1.20.5 blockCollisionShapes", "faces": list(FACES), "blocks": out,
            "wall_tests": ["post", "north", "south", "west", "east"], "wall_cover": cover}


def main() -> None:
    data = generate(load_shapes(sys.argv[1] if len(sys.argv) > 1 else None))
    target = ROOT / "world" / "data" / "face_sturdy.json"
    target.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {target} ({len(data['blocks'])} blocks)")


if __name__ == "__main__":
    main()
