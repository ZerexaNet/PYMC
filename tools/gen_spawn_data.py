#!/usr/bin/env python3
"""
Generate world/data/biome_spawns.json: which mobs spawn in every vanilla Minecraft 1.21.1 overworld biome.

Source: data/minecraft/worldgen/biome/*.json in the vanilla server jar (the inner one, in META-INF/versions):

    python3 tools/gen_spawn_data.py server-1.21.1.jar

Output: {"plains": {"monster": [["spider", weight, min group, max group], ...], "creature": [...]}, ...}, in
vanilla's order. Only the two categories PyMC spawns; biomes PyMC does not have (nether, end) are left out.
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "world" / "data" / "biome_spawns.json"
FOLDER = "data/minecraft/worldgen/biome/"


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from world.biomes import BIOME_NAME_TO_ID
    lines = []
    with zipfile.ZipFile(sys.argv[1]) as jar:
        for name in sorted(BIOME_NAME_TO_ID):
            short = name.removeprefix("minecraft:")
            spawners = json.loads(jar.read(f"{FOLDER}{short}.json"))["spawners"]
            entry = {category: [[e["type"].removeprefix("minecraft:"), e["weight"], e["minCount"], e["maxCount"]]
                                for e in spawners[category]] for category in ("monster", "creature")}
            lines.append(f"{json.dumps(short)}: {json.dumps(entry)}")
    OUT.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    print(f"{OUT}: {len(lines)} biomes")


if __name__ == "__main__":
    main()
