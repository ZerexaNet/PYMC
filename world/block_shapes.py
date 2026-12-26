"""Block collision classes derived from blocks.json (shared by mobs, spawning, physics)."""

from __future__ import annotations

import json
from functools import lru_cache


@lru_cache(maxsize=1)
def no_collision_states() -> frozenset[int]:
    """States an entity can walk through: air, plants, torches, fluids, fire, ..."""
    from .chunk_io import _find_blocks_json
    ids: set[int] = set()
    with open(_find_blocks_json(), "r", encoding="utf-8") as f:
        for block in json.load(f):
            name = block["name"]
            # a single snow layer has no collision box in vanilla; powder snow is walkable-into
            if block.get("boundingBox") == "empty" or name in ("powder_snow",):
                ids.update(range(block["minStateId"], block["maxStateId"] + 1))
            elif name == "snow":
                ids.add(block["minStateId"])  # layers=1
    return frozenset(ids)


# ------------------------------------------------------------ collision boxes

@lru_cache(maxsize=1)
def _boxes_by_state() -> list[tuple]:
    """world/data/collision_shapes.json (tools/gen_collision_shapes.py), one entry per state"""
    from pathlib import Path
    from .chunk_io import _find_blocks_json
    data = json.loads((Path(__file__).resolve().parent / "data" / "collision_shapes.json").read_text(encoding="utf-8"))
    shapes = [tuple(tuple(box) for box in shape) for shape in data["shapes"]]
    with open(_find_blocks_json(), "r", encoding="utf-8") as f:
        blocks = json.load(f)
    out: list[tuple] = [()] * (max(b["maxStateId"] for b in blocks) + 1)
    for block in blocks:
        numbers = data["blocks"][block["name"]]
        for k, state in enumerate(range(block["minStateId"], block["maxStateId"] + 1)):
            out[state] = shapes[numbers[k] if isinstance(numbers, list) else numbers]
    return out


def collision_boxes(state: int | None) -> tuple:
    """BlockState.getCollisionShape as boxes (x0, y0, z0, x1, y1, z1) inside the block's own cube"""
    return _boxes_by_state()[state] if state else ()


_FACES = (("west", "east"), ("down", "up"), ("north", "south"))


def clip_box(box, start, end, origin=(0, 0, 0)):
    """AABB.clip: (fraction of the way, face) where the line from start to end enters the box, or None. A line
    that starts inside the box does not enter it."""
    best = None
    for axis in range(3):
        way = end[axis] - start[axis]
        if abs(way) < 1.0e-7:
            continue
        plane = origin[axis] + (box[axis] if way > 0 else box[axis + 3])
        t = (plane - start[axis]) / way
        if not 0.0 < t < (1.0 if best is None else best[0]):
            continue
        if all(origin[o] + box[o] - 1.0e-7 < start[o] + (end[o] - start[o]) * t < origin[o] + box[o + 3] + 1.0e-7
               for o in range(3) if o != axis):
            best = t, _FACES[axis][0 if way > 0 else 1]
    return best


def raycast(get_block, start, end):
    """BlockGetter.clip with the collision shapes: (block position, face, point) of the first hit, or None.
    Chunks that are not loaded let the ray through."""
    from .vibrations import traverse_blocks
    shapes = _boxes_by_state()
    way = [e - s for s, e in zip(start, end)]
    if sum(v * v for v in way) < 1.0e-7:
        return None
    inside = [s + v * 0.001 for s, v in zip(start, way)]
    for pos in traverse_blocks(start, end):
        boxes = shapes[get_block(*pos) or 0]
        if not boxes:
            continue
        best = None
        for box in boxes:
            if all(pos[i] + box[i] <= inside[i] < pos[i] + box[i + 3] for i in range(3)):
                axis = max(range(3), key=lambda i: abs(way[i]))
                return pos, _FACES[axis][0 if way[axis] > 0 else 1], tuple(inside)
            hit = clip_box(box, start, end, pos)
            if hit is not None and (best is None or hit[0] < best[0]):
                best = hit
        if best is not None:
            return pos, best[1], tuple(s + v * best[0] for s, v in zip(start, way))
    return None
