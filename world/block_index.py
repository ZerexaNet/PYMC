"""Per-chunk positions of some blocks (daylight detectors, lightning rods), cached.

A chunk is scanned once and kept for REFRESH ticks; world edits drop its entry
(world/random_ticks.invalidate calls invalidate_all).
"""

from __future__ import annotations

from functools import cached_property

REFRESH = 1200
MIN_Y = -64

_INDEXES: list["ChunkBlockIndex"] = []


class ChunkBlockIndex:
    def __init__(self, key: str, names):
        self.key = "_block_index_" + key
        self.names = frozenset(names)
        _INDEXES.append(self)

    @cached_property
    def states(self) -> frozenset[int]:
        from .chunk_io import STATE_ID_TO_BLOCK
        return frozenset(s for s, (name, _) in STATE_ID_TO_BLOCK.items() if name in self.names)

    def scan(self, chunk) -> tuple[tuple[int, int, int], ...]:
        """(lx, y index, lz) of every matching block in a chunk array [y][z][x]."""
        states = self.states
        out = []
        for ly, layer in enumerate(chunk):
            for lz, row in enumerate(layer):
                if states.isdisjoint(row):
                    continue
                for lx, state in enumerate(row):
                    if state in states:
                        out.append((lx, ly, lz))
        return tuple(out)

    def cache(self, server) -> dict:
        return server.__dict__.setdefault(self.key, {})

    def stale(self, server, cx: int, cz: int, now: int) -> bool:
        entry = self.cache(server).get((cx, cz))
        return entry is None or now - entry[0] >= REFRESH or now < entry[0]

    def positions(self, server, cx: int, cz: int, now: int, rescan: bool = True):
        """World positions in a chunk, or None when the chunk is not loaded or (rescan False)
        was never scanned. A stale entry is scanned again when rescan is True."""
        cache = self.cache(server)
        entry = cache.get((cx, cz))
        if rescan and self.stale(server, cx, cz, now):
            chunk = server.world_storage.load_generated_chunk(cx, cz)
            if chunk is None:
                return None
            entry = cache[(cx, cz)] = (now, self.scan(chunk))
        if entry is None:
            return None
        return [(cx * 16 + lx, ly + MIN_Y, cz * 16 + lz) for lx, ly, lz in entry[1]]

    def invalidate(self, server, cx: int, cz: int) -> None:
        cache = server.__dict__.get(self.key)
        if cache:
            cache.pop((cx, cz), None)


def invalidate_all(server, cx: int, cz: int) -> None:
    for index in _INDEXES:
        index.invalidate(server, cx, cz)


def player_chunks(server) -> list[tuple[int, int]]:
    """Chunks loaded by any player (PyMC's stand-in for "loaded and ticking")."""
    out = set()
    for player in server.get_online_players():
        out.update(getattr(player, "loaded_chunks", ()))
    return sorted(out)
