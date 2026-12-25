"""Per-chunk positions of some blocks (daylight detectors, lightning rods, randomly ticking blocks, ...).

A chunk is scanned once, for all the indexes together: by the worker thread that prepares it for a player, else
when something asks for it. After that every block change updates the entry (``changed``), so no game tick has to
decode a chunk just to look for these blocks.
"""

from __future__ import annotations

import struct
import threading
from array import array
from functools import cached_property
from itertools import chain

MIN_Y = -64
MAX_CHUNKS = 8192

_INDEXES: list["ChunkBlockIndex"] = []
_CACHE = "_block_index"             # server attribute: (cx, cz) -> {index key: Cells}
_SCANNING = "_block_index_scans"    # server attribute: chunks being scanned -> changed since the scan began
_FLAT = "_flat_chunks"              # server attribute: see flat_chunks
_LOCK = threading.Lock()


class Cells(dict):
    """The matching cells of a chunk (y index << 8 | z << 4 | x -> state) and the sections they are in."""

    __slots__ = ("_sections",)

    @property
    def sections(self) -> tuple[int, ...]:
        try:
            return self._sections
        except AttributeError:
            self._sections = tuple(sorted({cell >> 12 for cell in self}))
            return self._sections

    def put(self, cell: int, state: int | None) -> None:
        """The block changed to ``state``, None for one that does not match."""
        known = cell in self
        if state is None:
            if known:
                del self[cell]
        else:
            self[cell] = state
        if known != (state is not None):
            try:
                del self._sections
            except AttributeError:
                pass


class ChunkBlockIndex:
    def __init__(self, key: str, names=(), states=None):
        """Index the blocks called ``names``, or the states that the function ``states`` returns."""
        self.key = key
        self.names = frozenset(names)
        self._states = states
        _INDEXES.append(self)
        _union.clear()

    @cached_property
    def states(self) -> frozenset[int]:
        if self._states is not None:
            return frozenset(self._states())
        from .chunk_io import STATE_ID_TO_BLOCK
        return frozenset(s for s, (name, _) in STATE_ID_TO_BLOCK.items() if name in self.names)

    def cells(self, server, cx: int, cz: int) -> Cells | None:
        """The matching cells, or None when the chunk was not scanned."""
        entry = _cache(server).get((cx, cz))
        return None if entry is None else entry.get(self.key)

    def stale(self, server, cx: int, cz: int) -> bool:
        return self.cells(server, cx, cz) is None

    def positions(self, server, cx: int, cz: int, rescan: bool = True):
        """World positions in a chunk, or None when the chunk does not exist or (rescan False) was not scanned."""
        cells = self.cells(server, cx, cz)
        if cells is None:
            chunk = server.world_storage.load_generated_chunk(cx, cz) if rescan else None
            if chunk is None:
                return None
            cells = scan_chunk(server, cx, cz, chunk)[self.key]
        return [(cx * 16 + (cell & 15), (cell >> 8) + MIN_Y, cz * 16 + (cell >> 4 & 15)) for cell in sorted(cells)]

    def invalidate(self, server, cx: int, cz: int) -> None:
        invalidate_all(server, cx, cz)


_union: list[frozenset[int]] = []


def _all_states() -> frozenset[int]:
    if not _union:
        _union.append(frozenset().union(*(index.states for index in _INDEXES)))
    return _union[0]


def _cache(server) -> dict:
    return server.__dict__.setdefault(_CACHE, {})


def _scan(chunk) -> dict[str, Cells]:
    wanted = _all_states()
    out = {index.key: Cells() for index in _INDEXES}
    for ly, layer in enumerate(chunk):
        flat = list(chain.from_iterable(layer))
        if (flat.count(flat[0]) == 256 and flat[0] not in wanted) or wanted.isdisjoint(flat):
            continue
        for i, state in enumerate(flat):
            if state in wanted:
                for index in _INDEXES:
                    if state in index.states:
                        out[index.key][ly << 8 | i] = state
    return out


def scan_chunk(server, cx: int, cz: int, chunk) -> dict[str, Cells]:
    """Scan a chunk array [y][z][x] and keep the result, unless the chunk changes meanwhile (another thread)."""
    key = (cx, cz)
    cache, scanning = _cache(server), server.__dict__.setdefault(_SCANNING, {})
    with _LOCK:
        scanning[key] = False
    entry = _scan(chunk)
    with _LOCK:
        if not scanning.pop(key, True):
            if len(cache) >= MAX_CHUNKS:
                keep = set(player_chunks(server))
                for old in [k for k in cache if k not in keep]:
                    del cache[old]
            cache[key] = entry
    return entry


def ensure(server, cx: int, cz: int, chunk) -> None:
    """Scan a chunk that is about to be sent to a player."""
    from . import daylight_detector, lightning, random_ticks, vibrations  # noqa: F401  (they register the indexes)
    if (cx, cz) not in _cache(server):
        scan_chunk(server, cx, cz, chunk)


def changed(server, changes) -> None:
    """Blocks changed: (x, y, z, new state) each."""
    wanted = _all_states()
    cache = _cache(server)
    flat = server.__dict__.get(_FLAT)
    scanning = server.__dict__.get(_SCANNING)
    with _LOCK:
        for x, y, z, state in changes:
            key = (x >> 4, z >> 4)
            if scanning and key in scanning:
                scanning[key] = True
            if flat and key in flat:
                flat[key][(y - MIN_Y) << 8 | (z & 15) << 4 | (x & 15)] = state
            entry = cache.get(key)
            if entry is None:
                continue
            cell = (y - MIN_Y) << 8 | (z & 15) << 4 | (x & 15)
            interesting = state in wanted
            for index in _INDEXES:
                cells = entry.get(index.key)
                if cells is not None and (interesting or cells):
                    cells.put(cell, state if interesting and state in index.states else None)


def invalidate_all(server, cx: int, cz: int) -> None:
    """The chunk was replaced: scan it again when it is needed."""
    with _LOCK:
        _cache(server).pop((cx, cz), None)
        server.__dict__.get(_FLAT, {}).pop((cx, cz), None)
        scanning = server.__dict__.get(_SCANNING)
        if scanning and (cx, cz) in scanning:
            scanning[(cx, cz)] = True


def flatten(chunk) -> array:
    """[y][z][x] block lists -> uint16 array in y, z, x order."""
    flat = array("H")
    flat.frombytes(struct.pack(f"={len(chunk) * 256}H", *chain.from_iterable(chain.from_iterable(chunk))))
    return flat


FLAT_TICKS = 20


def flat_chunks(server):
    """get_chunk(cx, cz) -> flattened chunk or None, for the C++ explosion code. The arrays are kept while there
    are explosions, and updated by ``changed``: flattening a chunk takes longer than a blast."""
    kept = server.__dict__.setdefault(_FLAT, {})
    storage = server.world_storage

    def get_chunk(cx: int, cz: int):
        flat = kept.get((cx, cz))
        if flat is None:
            chunk = storage.load_generated_chunk(cx, cz)
            if chunk is None:
                return None
            flat = kept[(cx, cz)] = flatten(chunk)
        return flat
    return get_chunk


def expire_flat_chunks(server, exploded: bool) -> None:
    """Once per tick: forget the flattened chunks FLAT_TICKS after the last explosion."""
    state = server.__dict__
    if exploded:
        state["_flat_age"] = 0
    elif _FLAT in state:
        state["_flat_age"] = state.get("_flat_age", 0) + 1
        if state["_flat_age"] > FLAT_TICKS:
            del state[_FLAT]


def player_chunks(server) -> list[tuple[int, int]]:
    """Chunks loaded by any player (PyMC's stand-in for "loaded and ticking")."""
    out = set()
    for player in server.get_online_players():
        out.update(getattr(player, "loaded_chunks", ()))
    return sorted(out)
