# ============================================================
# PyMC - 世界编辑基础能力
# 用于方块查询、单点改块、区域填充、区域复制
# ============================================================

from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
from .blocks import AIR

MIN_Y = -64
MAX_Y = 319


def normalize_block_name(spec: str) -> str:
    spec = spec.strip().lower()
    if not spec:
        return "minecraft:air"
    if ":" not in spec:
        spec = f"minecraft:{spec}"
    return spec


def resolve_block_state(spec: str) -> int | None:
    """Block state argument: ``name`` or ``name[prop=value,...]`` (vanilla /setblock syntax)."""
    spec = spec.strip()
    properties = {}
    if "[" in spec and spec.endswith("]"):
        spec, _, inner = spec[:-1].partition("[")
        for part in inner.split(","):
            if not part.strip():
                continue
            key, sep, value = part.partition("=")
            if not sep:
                return None
            properties[key.strip().lower()] = value.strip().lower()
    state = BLOCK_NAME_TO_DEFAULT_STATE.get(normalize_block_name(spec))
    if state is None or not properties:
        return state
    from .chunk_io import BLOCK_KEY_TO_STATE_ID, STATE_ID_TO_BLOCK
    name, defaults = STATE_ID_TO_BLOCK[state]
    if any(key not in defaults for key in properties):
        return None
    merged = dict(defaults)
    merged.update(properties)
    return BLOCK_KEY_TO_STATE_ID.get((name, tuple(sorted(merged.items()))))


def get_world_block(server, x: int, y: int, z: int) -> int | None:
    if y < MIN_Y or y > MAX_Y:
        return None
    chunk_x = x >> 4
    chunk_z = z >> 4
    chunk_blocks = server.world_storage.load_generated_chunk(chunk_x, chunk_z)
    if chunk_blocks is None:
        return None
    local_x = x & 15
    local_z = z & 15
    return int(chunk_blocks[y - MIN_Y][local_z][local_x])


def _load_chunk_for_edit(server, chunk_x: int, chunk_z: int):
    chunk_blocks = server.world_storage.load_generated_chunk(chunk_x, chunk_z)
    if chunk_blocks is None:
        if getattr(server, "_use_native_terrain", False) and hasattr(server.terrain_generator, "generate_chunk_with_heightmap"):
            chunk_blocks, _ = server.terrain_generator.generate_chunk_with_heightmap(chunk_x, chunk_z)
        else:
            chunk_blocks = server.terrain_generator.generate_chunk(chunk_x, chunk_z)
    return chunk_blocks


def _get_edit_chunk(
    server,
    chunk_cache: dict[tuple[int, int], list[list[list[int]]]],
    chunk_x: int,
    chunk_z: int,
):
    key = (chunk_x, chunk_z)
    if key not in chunk_cache:
        chunk_cache[key] = _load_chunk_for_edit(server, chunk_x, chunk_z)
    return chunk_cache[key]


def _save_dirty_chunks(
    server,
    chunk_cache: dict[tuple[int, int], list[list[list[int]]]],
    dirty_chunks: set[tuple[int, int]],
    flags: int = 3,
    by_player: bool = True,
):
    for chunk_x, chunk_z in dirty_chunks:
        chunk_blocks = chunk_cache[(chunk_x, chunk_z)]
        # a block change leaves the biomes alone; they are only made for a chunk that was not stored yet
        known = getattr(server.world_storage, "has_biomes", None)
        biome_sampler = getattr(server, "biome_sampler", None) if known is None or not known(chunk_x, chunk_z) else None
        chunk_biomes = (biome_sampler.build_chunk_biome_sections(chunk_x, chunk_z, chunk_blocks)
                        if biome_sampler is not None else None)
        server.world_storage.save_generated_chunk(chunk_x, chunk_z, chunk_blocks, chunk_biomes)
    changes = chunk_cache.pop(_CHANGES, None)
    if changes:
        from .block_index import changed
        changed(server, [(x, y, z, new) for x, y, z, _, new in changes])
    _notify_redstone(server, changes, flags, by_player)
    if changes and len(changes) <= NOTIFY_LIMIT:
        from .fluids import notify
        notify(server, [change[:3] for change in changes])


# every edit made through this module, as (x, y, z, old, new), so the redstone
# engine can run the vanilla setBlock side effects (block/shape updates)
_CHANGES = "__changes__"
NOTIFY_LIMIT = 32768


def _notify_redstone(server, changes, flags: int = 3, by_player: bool = True):
    engine = getattr(server, "redstone_engine", None)
    if engine is None or not changes:
        return
    if len(changes) > NOTIFY_LIMIT:
        # too many to update one by one: at least make the native engine re-read those chunks
        invalidate = getattr(engine, "invalidate_chunk", None)
        if invalidate is not None:
            for cx, cz in {(x >> 4, z >> 4) for x, _, z, _, _ in changes}:
                invalidate(cx, cz)
        return
    for x, y, z, old, new in changes:
        if flags == 3 and by_player:
            engine.on_block_change(x, y, z, old, new)
        else:
            engine.on_block_change(x, y, z, old, new, by_player=by_player, flags=flags)


def _set_block_in_cache(
    server,
    chunk_cache: dict[tuple[int, int], list[list[list[int]]]],
    dirty_chunks: set[tuple[int, int]],
    x: int,
    y: int,
    z: int,
    block_state: int,
) -> bool:
    if y < MIN_Y or y > MAX_Y:
        return False
    chunk_x = x >> 4
    chunk_z = z >> 4
    chunk_blocks = _get_edit_chunk(server, chunk_cache, chunk_x, chunk_z)
    local_x = x & 15
    local_z = z & 15
    y_index = y - MIN_Y
    if y_index < 0 or y_index >= len(chunk_blocks):
        return False
    old = int(chunk_blocks[y_index][local_z][local_x])
    if old == int(block_state):
        return False
    chunk_blocks[y_index][local_z][local_x] = int(block_state)
    dirty_chunks.add((chunk_x, chunk_z))
    chunk_cache.setdefault(_CHANGES, []).append((x, y, z, old, int(block_state)))
    return True


def _get_block_from_cache(
    server,
    chunk_cache: dict[tuple[int, int], list[list[list[int]]]],
    x: int,
    y: int,
    z: int,
) -> int | None:
    if y < MIN_Y or y > MAX_Y:
        return None
    chunk_x = x >> 4
    chunk_z = z >> 4
    chunk_blocks = _get_edit_chunk(server, chunk_cache, chunk_x, chunk_z)
    local_x = x & 15
    local_z = z & 15
    return int(chunk_blocks[y - MIN_Y][local_z][local_x])


def set_world_block(server, x: int, y: int, z: int, block_state: int, flags: int = 3,
                    by_player: bool = True) -> set[tuple[int, int]]:
    """Set one block. ``flags`` are vanilla Level.setBlock flags passed to the
    redstone engine (3 = neighbour and shape updates, 2 = shape updates only)."""
    chunk_cache: dict[tuple[int, int], list[list[list[int]]]] = {}
    dirty_chunks: set[tuple[int, int]] = set()
    if not _set_block_in_cache(server, chunk_cache, dirty_chunks, x, y, z, block_state):
        return set()
    _save_dirty_chunks(server, chunk_cache, dirty_chunks, flags=flags, by_player=by_player)
    return dirty_chunks


def fill_box_detailed(
    server,
    x1: int,
    y1: int,
    z1: int,
    x2: int,
    y2: int,
    z2: int,
    block_state: int,
) -> tuple[int, set[tuple[int, int]], list[tuple[int, int, int, int]]]:
    min_x, max_x = sorted((x1, x2))
    min_y, max_y = sorted((y1, y2))
    min_z, max_z = sorted((z1, z2))

    chunk_cache: dict[tuple[int, int], list[list[list[int]]]] = {}
    dirty_chunks: set[tuple[int, int]] = set()
    changed_positions = 0
    changed_blocks: list[tuple[int, int, int, int]] = []

    for x in range(min_x, max_x + 1):
        for y in range(min_y, max_y + 1):
            if y < MIN_Y or y > MAX_Y:
                continue
            for z in range(min_z, max_z + 1):
                if _set_block_in_cache(server, chunk_cache, dirty_chunks, x, y, z, block_state):
                    changed_positions += 1
                    changed_blocks.append((x, y, z, int(block_state)))

    _save_dirty_chunks(server, chunk_cache, dirty_chunks)
    return changed_positions, dirty_chunks, changed_blocks


def _ranges_overlap(a_min: int, a_max: int, b_min: int, b_max: int) -> bool:
    return not (a_max < b_min or b_max < a_min)


def clone_box_detailed(
    server,
    x1: int,
    y1: int,
    z1: int,
    x2: int,
    y2: int,
    z2: int,
    dest_x: int,
    dest_y: int,
    dest_z: int,
    *,
    mask_mode: str = "replace",
    clone_mode: str = "normal",
    filter_block_state: int | None = None,
) -> tuple[int, set[tuple[int, int]], list[tuple[int, int, int, int]]]:
    min_x, max_x = sorted((x1, x2))
    min_y, max_y = sorted((y1, y2))
    min_z, max_z = sorted((z1, z2))

    size_x = max_x - min_x + 1
    size_y = max_y - min_y + 1
    size_z = max_z - min_z + 1

    dest_max_x = dest_x + size_x - 1
    dest_max_y = dest_y + size_y - 1
    dest_max_z = dest_z + size_z - 1

    overlaps = (
        _ranges_overlap(min_x, max_x, dest_x, dest_max_x)
        and _ranges_overlap(min_y, max_y, dest_y, dest_max_y)
        and _ranges_overlap(min_z, max_z, dest_z, dest_max_z)
    )
    if overlaps and clone_mode == "normal":
        raise ValueError("source and destination overlap")

    chunk_cache: dict[tuple[int, int], list[list[list[int]]]] = {}
    dirty_chunks: set[tuple[int, int]] = set()
    source_snapshot: list[tuple[int, int, int, int]] = []
    for offset_y in range(size_y):
        src_y = min_y + offset_y
        if src_y < MIN_Y or src_y > MAX_Y:
            continue
        for offset_z in range(size_z):
            src_z = min_z + offset_z
            for offset_x in range(size_x):
                src_x = min_x + offset_x
                block_state = _get_block_from_cache(server, chunk_cache, src_x, src_y, src_z)
                if block_state is None:
                    block_state = AIR
                source_snapshot.append((offset_x, offset_y, offset_z, int(block_state)))

    changed_positions = 0
    written_destinations: set[tuple[int, int, int]] = set()
    changed_blocks: list[tuple[int, int, int, int]] = []

    for offset_x, offset_y, offset_z, block_state in source_snapshot:
        if mask_mode == "masked" and block_state == AIR:
            continue
        if mask_mode == "filtered" and block_state != int(filter_block_state or AIR):
            continue

        target_x = dest_x + offset_x
        target_y = dest_y + offset_y
        target_z = dest_z + offset_z
        if _set_block_in_cache(server, chunk_cache, dirty_chunks, target_x, target_y, target_z, block_state):
            changed_positions += 1
            written_destinations.add((target_x, target_y, target_z))
            changed_blocks.append((target_x, target_y, target_z, int(block_state)))

    if clone_mode == "move":
        for offset_x, offset_y, offset_z, block_state in source_snapshot:
            if mask_mode == "masked" and block_state == AIR:
                continue
            if mask_mode == "filtered" and block_state != int(filter_block_state or AIR):
                continue

            source_x = min_x + offset_x
            source_y = min_y + offset_y
            source_z = min_z + offset_z
            if (source_x, source_y, source_z) in written_destinations:
                continue
            if _set_block_in_cache(server, chunk_cache, dirty_chunks, source_x, source_y, source_z, AIR):
                changed_positions += 1
                changed_blocks.append((source_x, source_y, source_z, AIR))

    _save_dirty_chunks(server, chunk_cache, dirty_chunks)
    return changed_positions, dirty_chunks, changed_blocks
