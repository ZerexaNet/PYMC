#!/usr/bin/env python3
"""
Generate world/data/legacy_solid.json: BlockState.isSolid() of every block state.

isSolid is the legacy "solid" flag (BlockBehaviour.Properties.forceSolidOn/Off, else
calculateSolid from the collision box). CactusBlock.canSurvive reads it from its four
horizontal neighbours. It does not follow from the collision shapes alone (signs,
banners, fence gates, pressure plates, ... are forced solid; ladders, snow, scaffolding
are forced not solid), so it is taken from the 1.21.1 server itself:

    java -cp "<server-1.21.1.jar>:<its libraries>" tools/DumpLegacySolid.java > solid.txt
    python3 tools/gen_legacy_solid.py solid.txt

The dump is one line "SOLID <0/1 per state id>" (other lines, such as the server's
log, are ignored). world/blocks.json gives the names and state ranges; the script
checks that the state counts match.

Output: {"source": ..., "blocks": {name: 0 | 1 | [0/1 per state]}}.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_dump(path: Path) -> str:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        idx = line.find("SOLID ")
        if idx >= 0:
            return line[idx + 6:].strip()
    raise SystemExit(f"{path}: no SOLID line")


def generate(bits: str) -> dict:
    blocks = json.loads((ROOT / "world" / "blocks.json").read_text(encoding="utf-8"))
    total = max(b["maxStateId"] for b in blocks) + 1
    if len(bits) != total:
        raise SystemExit(f"dump has {len(bits)} states, blocks.json {total}")
    out = {}
    for block in blocks:
        values = [int(c) for c in bits[block["minStateId"]:block["maxStateId"] + 1]]
        out[block["name"]] = values[0] if len(set(values)) == 1 else values
    return {"source": "minecraft 1.21.1 server, BlockState.isSolid (tools/DumpLegacySolid.java)", "blocks": out}


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    data = generate(read_dump(Path(sys.argv[1])))
    target = ROOT / "world" / "data" / "legacy_solid.json"
    target.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {target} ({sum(1 for v in data['blocks'].values() if v)} blocks with solid states)")


if __name__ == "__main__":
    main()
