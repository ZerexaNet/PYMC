#!/usr/bin/env python3
"""
Generate world/data/advancements.json: the vanilla Minecraft 1.21.1 advancements that have a display
(the recipe advancements are left out), with item, block and entity tags resolved.

Source: misode/mcmeta, branch ``1.21.1-summary``.

    python3 tools/gen_advancement_data.py [cache_dir]

Output: {"story/root": the vanilla JSON without "minecraft:" in the parent, sorted by name, ...}
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = "https://raw.githubusercontent.com/misode/mcmeta/1.21.1-summary/data/"
FILES = {"advancement": "advancement/data.min.json", "items": "tag/item/data.min.json",
         "blocks": "tag/block/data.min.json", "type": "tag/entity_type/data.min.json"}


def fetch(cache: Path, name: str) -> dict:
    path = cache / f"advancement_{name}.json"
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(SUMMARY + FILES[name], timeout=120) as response:
            path.write_bytes(response.read())
    return json.loads(path.read_text(encoding="utf-8"))


def ns(name: str) -> str:
    return name if ":" in name else "minecraft:" + name


def members(tags: dict, tag: str) -> list[str]:
    out: list[str] = []
    for value in tags[tag.removeprefix("minecraft:")]["values"]:
        out += members(tags, value[1:]) if value.startswith("#") else [ns(value)]
    return list(dict.fromkeys(out))


def resolve(value, tags: dict, key: str = ""):
    """Item, block and entity type predicates: an id, a tag or a list become a list of ids."""
    names = [value] if isinstance(value, str) else value
    if key in tags and isinstance(names, list) and all(isinstance(name, str) for name in names):
        out: list[str] = []
        for name in names:
            out += members(tags[key], name[1:]) if name.startswith("#") else [ns(name)]
        return out
    if isinstance(value, dict):
        return {k: v if k == "type" and "type_specific" == key else resolve(v, tags, k) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, tags) for v in value]
    return value


def main() -> None:
    cache = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / ".cache"
    tags = {name: fetch(cache, name) for name in ("items", "blocks", "type")}
    out = {}
    for name, raw in sorted(fetch(cache, "advancement").items()):
        if "display" not in raw:
            continue
        entry = {"display": raw["display"], "criteria": {}, "requirements": raw["requirements"]}
        if "parent" in raw:
            entry["parent"] = raw["parent"].removeprefix("minecraft:")
        for criterion, value in raw["criteria"].items():
            entry["criteria"][criterion] = {"trigger": value["trigger"].removeprefix("minecraft:"),
                                            "conditions": resolve(value.get("conditions", {}), tags)}
        for key in ("rewards", "sends_telemetry_event"):
            if key in raw:
                entry[key] = raw[key]
        out[name] = entry
    path = ROOT / "world" / "data" / "advancements.json"
    path.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(out)} advancements, {path.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main()
