"""
Native (C++) vanilla engine: block updates / redstone, hoppers and explosions.

native/vanilla is a line-by-line port of world/rs (same update order, same
quasi-connectivity, BUD, 0-tick and TNT-duplication behaviour, each switchable
through world/tech_features.py) and adds the
vanilla hopper block entity. NativeRedstoneEngine has the same interface as
RedstoneEngine; the Python engine stays as the fallback and as the reference
the native one is tested against (tests/test_native_engine.py).

Set PYMC_NATIVE_ENGINE=0 to force the Python engine.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import threading
from array import array
from itertools import chain
from pathlib import Path

from . import RedstoneEngine, _holds_placeable_item, registry
from .core import name_of

logger = logging.getLogger("PyMC.红石")

ABI_VERSION = 15

LOAD_CHUNK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_uint16))
CONTAINER_SIGNAL = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
ENTITY_COUNT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
INV_GET = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.POINTER(ctypes.c_int32), ctypes.c_int)
CAN_PLACE = ctypes.CFUNCTYPE(ctypes.c_int, *([ctypes.c_int] * 7))
TAKE = ctypes.CFUNCTYPE(None, *([ctypes.c_int] * 6))
GIVE = ctypes.CFUNCTYPE(None, *([ctypes.c_int] * 7))
PICKUP = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
COMPOST = ctypes.CFUNCTYPE(ctypes.c_double, ctypes.c_int)

CHUNK_BYTES = 384 * 16 * 16 * 2

FX_DROP, FX_SOUND, FX_NOTE, FX_DISPENSE, FX_PRIME_TNT, FX_BURNOUT, FX_CRAFT, FX_GAME_EVENT = 1, 2, 3, 4, 5, 6, 7, 8
FX_SHRIEKER_RESPOND = 9
GAME_EVENTS = {1: "block_activate", 2: "block_deactivate", 3: "block_attach", 4: "block_detach", 5: "block_open",
               6: "block_close", 7: "block_destroy", 8: "note_block_play", 9: "prime_fuse"}
SOUNDS = {1: "minecraft:block.lever.click", 2: "minecraft:block.stone_button.click_on",
          3: "minecraft:block.wooden_button.click_on", 4: "minecraft:block.piston.extend",
          5: "minecraft:block.piston.contract", 6: "minecraft:block.composter.fill",
          7: "minecraft:block.composter.fill_success", 8: "minecraft:block.composter.empty",
          9: "minecraft:block.composter.ready", 10: "minecraft:block.copper_bulb.turn_on",
          11: "minecraft:block.copper_bulb.turn_off", 12: "minecraft:block.sculk_sensor.clicking",
          13: "minecraft:block.sculk_sensor.clicking_stop"}
FURNACES = ("furnace", "blast_furnace", "smoker")
DIR_NAMES = ("down", "up", "north", "south", "west", "east")

# ----------------------------------------------------------------- loading

_lib = None
_lib_lock = threading.Lock()
_lib_failed = False


def _candidates() -> list[Path]:
    from .._native_build import build_cache_dir, vanilla_library_name
    name = vanilla_library_name()
    roots = [Path(__file__).resolve().parent.parent.parent, Path.cwd(), Path(sys.argv[0]).resolve().parent,
             Path(sys.executable).resolve().parent]
    compiled = globals().get("__compiled__")
    if compiled is not None and hasattr(compiled, "containing_dir"):
        roots.insert(0, Path(compiled.containing_dir).resolve())
    found = []
    for root in roots:
        for rel in ("native", "build/stage/native", "."):
            found.append(root / rel / name)
    found.append(build_cache_dir() / name)
    return found


def _try_load(path: Path):
    try:
        lib = ctypes.CDLL(str(path))
        if lib.vrs_version() != ABI_VERSION:
            return None
    except (OSError, AttributeError):
        return None
    _declare(lib)
    return lib


def _declare(lib):
    i, i32p, d = ctypes.c_int, ctypes.POINTER(ctypes.c_int32), ctypes.c_double
    lib.vrs_init.argtypes = [ctypes.c_char_p]
    lib.vrs_set_shape_tables.argtypes = [ctypes.c_char_p, ctypes.c_char_p, i]
    lib.vrs_set_plant_flags.argtypes = [ctypes.c_char_p, i]
    lib.vrs_set_callbacks.argtypes = [LOAD_CHUNK, CONTAINER_SIGNAL, ENTITY_COUNT]
    lib.vrs_set_chunk_limit.argtypes = [i]
    lib.vrs_set_hopper_callbacks.argtypes = [INV_GET, CAN_PLACE, TAKE, GIVE, PICKUP, COMPOST, i]
    lib.vrs_tick_hopper_minecarts.argtypes = [i32p, ctypes.POINTER(d), ctypes.POINTER(ctypes.c_uint8), i]
    for name in ("vrs_drain_changes", "vrs_drain_effects", "vrs_drain_actions", "vrs_drain_hopper_changes",
                 "vrs_drain_hopper_counted",
                 "vrs_export_ticks", "vrs_export_comparators", "vrs_export_sculk"):
        getattr(lib, name).argtypes = [i32p, i]
    lib.vrs_tick_hoppers.argtypes = [i32p, i]
    lib.vrs_block_changed.argtypes = [i, i, i, i, i, i, i]
    lib.vrs_game_time.restype = ctypes.c_int64
    lib.vrs_set_game_time.argtypes = [ctypes.c_int64]
    lib.vrs_block_index.argtypes = [ctypes.c_char_p]
    lib.vrs_explosion_blocks.argtypes = [i, i32p, ctypes.POINTER(ctypes.c_void_p), i, i, d, d, d, d,
                                         ctypes.POINTER(d), i32p, i]
    lib.vrs_exposure.argtypes = [i, i32p, ctypes.POINTER(ctypes.c_void_p), i, i] + [d] * 9
    lib.vrs_exposure.restype = d
    lib.vrs_set_rule.argtypes = [i, ctypes.c_int64]
    lib.vrs_get_rule.argtypes = [i]
    lib.vrs_get_rule.restype = ctypes.c_int64
    lib.vrs_skipped_updates.restype = ctypes.c_int64
    lib.vrs_update_errors.restype = ctypes.c_int64
    lib.vrs_last_update_error.argtypes = [i32p, ctypes.c_char_p, i]
    lib.vrs_last_update_error.restype = None
    vp = ctypes.c_void_p
    lib.vrs_light_set_tables.argtypes = [vp, vp, i]
    lib.vrs_light_compute.argtypes = [vp, i, vp, vp]
    lib.vrs_biome_create.argtypes = [ctypes.POINTER(d), i, ctypes.c_char_p]
    lib.vrs_biome_create.restype = vp
    lib.vrs_biome_destroy.argtypes = [vp]
    lib.vrs_biome_sections.argtypes = [vp, i, i, ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32)]


def load_library():
    """The native engine library (built from source when needed), or None."""
    global _lib, _lib_failed
    if _lib is not None or _lib_failed:
        return _lib
    with _lib_lock:
        if _lib is not None or _lib_failed:
            return _lib
        if os.environ.get("PYMC_NATIVE_ENGINE", "1") in ("0", "false", "no", "off"):
            _lib_failed = True
            return None
        from .._native_build import build_vanilla_library
        from ..chunk_io import _find_blocks_json
        lib = None
        source_tree = (Path(__file__).resolve().parent.parent.parent / "native" / "vanilla" / "api.cpp").exists()
        if source_tree:
            built = build_vanilla_library()       # rebuilds when the sources changed
            if built:
                lib = _try_load(Path(built))
        if lib is None:
            for path in _candidates():
                if path.exists():
                    lib = _try_load(path)
                    if lib is not None:
                        break
        if lib is None or not lib.vrs_init(_find_blocks_json().encode("utf-8")):
            logger.info("Native redstone/hopper/explosion engine unavailable; using the Python engine")
            _lib_failed = True
            return None
        from .blocks import face_masks, wall_cover_masks
        faces, cover = face_masks(), wall_cover_masks()
        lib.vrs_set_shape_tables(faces, cover, len(faces))
        from .blocks import plant_flags
        flags = plant_flags()
        lib.vrs_set_plant_flags(flags, len(flags))
        _lib = lib
        logger.info("Native redstone/hopper/explosion engine loaded")
        return _lib


def native_available() -> bool:
    return load_library() is not None


def _flat(chunk) -> array:
    from ..block_index import flatten
    """[y][z][x] block lists (or a flat array) -> flat uint16 array."""
    if isinstance(chunk, array) and chunk.typecode == "H":
        return chunk
    return flatten(chunk)


# ------------------------------------------------------------- explosions

class ExplosionChunks:
    """The chunks around an explosion for the C++ block rays and for getSeenPercent."""

    def __init__(self, get_chunk, x: float, y: float, z: float, power: float):
        self.lib = load_library()
        self.center = (x, y, z)
        self.power = power
        reach = max(power * 1.3 / 0.22500001 * 0.3 + 2, power * 2.0 + 3)
        self.chunks = _chunk_set(get_chunk, x, y, z, reach)

    def blocks(self, rand: list[float]) -> list[tuple[int, int, int]]:
        """Explosion.explode(): the positions the rays destroy."""
        keys, ptrs, ymin, rows, keep = self.chunks
        rnd = (ctypes.c_double * len(rand))(*rand)
        n = max(0, self.lib.vrs_explosion_blocks(len(keep), keys, ptrs, ymin, rows, *self.center, self.power, rnd,
                                                 _EXPLOSION_OUT, 65536))
        flat = _EXPLOSION_OUT[:n * 3]
        return list(zip(flat[0::3], flat[1::3], flat[2::3]))

    def exposure(self, center, box) -> float:
        """Explosion.getSeenPercent"""
        (x0, y0, z0), (x1, y1, z1) = box
        keys, ptrs, ymin, rows, keep = self.chunks
        return self.lib.vrs_exposure(len(keep), keys, ptrs, ymin, rows, center[0], center[1], center[2],
                                     x0, y0, z0, x1, y1, z1)


_EXPLOSION_OUT = (ctypes.c_int32 * (3 * 65536))()


def _chunk_set(get_chunk, x: float, y: float, z: float, reach: float):
    """The rows of the chunks within reach, as flat uint16 buffers."""
    import math
    ymin = max(-64, math.floor(y - reach))
    ymax = min(319, math.floor(y + reach))
    rows = max(0, ymax - ymin + 1)
    keys, buffers = [], []
    for cx in range(math.floor(x - reach) >> 4, (math.floor(x + reach) >> 4) + 1):
        for cz in range(math.floor(z - reach) >> 4, (math.floor(z + reach) >> 4) + 1):
            chunk = get_chunk(cx, cz)
            if chunk is None:
                continue
            keys.extend((cx, cz))
            if isinstance(chunk, array):
                buffers.append(chunk[(ymin + 64) * 256:(ymax + 65) * 256])
            else:
                buffers.append(array("H", chain.from_iterable(chain.from_iterable(chunk[ymin + 64:ymax + 65]))))
    key_arr = (ctypes.c_int32 * max(1, len(keys)))(*keys)
    ptr_arr = (ctypes.c_void_p * max(1, len(buffers)))(*[b.buffer_info()[0] for b in buffers])
    return key_arr, ptr_arr, ymin, rows, buffers


# ------------------------------------------------------------------ engine

def slot_accepts_through_face(container, slot: int, stack) -> bool:
    """canPlaceItem for the slots _block_slots marks "checked per item" (flag 2): shulker boxes,
    brewing stands, crafters, else a furnace's fuel slot."""
    from ..crafting import FUEL_VALUES
    kind = getattr(container, "type", "")
    if kind == "shulker_box":
        from ..block_behavior import container_may_place
        return container_may_place(container, slot, stack.item_id)
    if kind == "brewing_stand":
        from ..block_behavior import brewing_can_place
        return brewing_can_place(container, slot, stack.item_id)
    if kind == "crafter":
        from ..crafter import can_place_item
        return can_place_item(container, slot, stack)
    return FUEL_VALUES.get(stack.item_id, 0) > 0 or stack.item_id == "minecraft:bucket"


class NativeRedstoneEngine(RedstoneEngine):
    """RedstoneEngine on top of native/vanilla (plus vanilla hoppers)."""

    DEFAULT_CHUNK_LIMIT = 256   # chunks kept in the C++ mirror (about 196 KB each)

    def __init__(self, server):
        lib = load_library()
        if lib is None:
            raise RuntimeError("native engine unavailable")
        lib.vrs_reset()                                        # fresh state for this server
        self.lib = lib
        self.server = server
        self.level = None
        self.visual_updates: list = []
        self.pending_effects: list = []
        self.block_actions: list = []
        self._game_events: list = []            # (pos, event, affected state or None), for world/vibrations.py
        self._item_keys: dict = {}
        self._item_proto: list = [None]
        self._buf = (ctypes.c_int32 * (6 * 4096))()
        from ..inventory import ItemStack
        bone_meal = self._item_key(ItemStack("minecraft:bone_meal", 1))
        self._callbacks = (LOAD_CHUNK(self._cb_load_chunk), CONTAINER_SIGNAL(self._cb_container_signal),
                           ENTITY_COUNT(self._cb_entity_count), INV_GET(self._cb_inv_get),
                           CAN_PLACE(self._cb_can_place), TAKE(self._cb_take), GIVE(self._cb_give),
                           PICKUP(self._cb_pickup), COMPOST(self._cb_compost))
        lib.vrs_set_callbacks(*self._callbacks[:3])
        limit = int(server.config.get("redstone-chunk-cache", self.DEFAULT_CHUNK_LIMIT)) \
            if isinstance(getattr(server, "config", None), dict) else self.DEFAULT_CHUNK_LIMIT
        lib.vrs_set_chunk_limit(limit)
        lib.vrs_set_hopper_callbacks(*self._callbacks[3:], bone_meal)
        self._block_names = self._registry_names()
        # 生电开关: the native engine keeps its own copy, pushed now and on every change
        from .. import tech_features
        for name in tech_features.names():
            self._apply_rule(name, tech_features.get(name))
        tech_features.subscribe(self._apply_rule)
        self._skipped_updates = 0
        self._load_ticks()

    def _apply_rule(self, name, value):
        from ..tech_features import NATIVE_IDS
        if name in NATIVE_IDS:
            self.lib.vrs_set_rule(NATIVE_IDS[name], int(value))

    @staticmethod
    def _registry_names() -> dict:
        from ..chunk_io import _find_blocks_json
        with open(_find_blocks_json(), "r", encoding="utf-8") as f:
            return {b["id"]: "minecraft:" + b["name"] for b in json.load(f)}

    # -------------------------------------------------------------- callbacks

    def _cb_load_chunk(self, cx, cz, out):
        try:
            storage = getattr(self.server, "world_storage", None)
            chunk = storage.load_generated_chunk(cx, cz) if storage is not None else None
            if chunk is None:
                return 0
            flat = _flat(chunk)
            if len(flat) != CHUNK_BYTES // 2:
                return 0
            ctypes.memmove(out, flat.buffer_info()[0], CHUNK_BYTES)
            return 1
        except Exception:
            logger.exception("native engine: chunk load failed")
            return 0

    def _cb_container_signal(self, x, y, z):
        try:
            from .blocks import container_signal
            return container_signal((x, y, z))
        except Exception:
            return 0

    def _cb_entity_count(self, x, y, z, mode):
        try:
            if mode in (4, 5):
                from ..minecart import detector_minecarts, detector_signal
                if mode == 4:
                    return len(detector_minecarts(self.server, x, y, z))
                return detector_signal(self.server, x, y, z)
            if mode == 6:
                from ..arrows import in_button
                return int(in_button(self.server, (x, y, z)))
            if mode == 3:
                from types import SimpleNamespace
                return int(registry().get("minecraft:tripwire")._entities_inside(
                    SimpleNamespace(server=self.server), (x, y, z)))
            return _plate_count(self.server, x, y, z, mode)
        except Exception:
            logger.exception("native engine: entity query failed")
            return 0

    def _item_key(self, stack) -> int:
        """Small integer for an item kind (id + damage + components); equal keys stack together."""
        ident = (stack.item_id, stack.damage, repr(sorted(stack.nbt.items())) if stack.nbt else "")
        key = self._item_keys.get(ident)
        if key is None:
            key = len(self._item_proto)
            self._item_keys[ident] = key
            proto = stack.copy()
            proto.count = 1
            self._item_proto.append(proto)
        return key

    def _owner_container(self, kind, a, b, c):
        """The ContainerData holding an owner's slots (kind 0: block at a,b,c; kind 1: entity a)."""
        if kind == 1:
            manager = getattr(self.server, "entity_manager", None)
            entity = manager.get_entity(a) if manager is not None else None
            if entity is None or not getattr(entity, "alive", True):
                return None
            return getattr(entity, "container", None)
        from ..block_behavior import container_manager
        return container_manager.get_container(a, b, c)

    def _cb_inv_get(self, kind, a, b, c, face, out, cap):
        """Slots of the container at a block (block container, else a container minecart there) or of an entity."""
        try:
            records = []          # (owner kind, a, b, c, slot, stack, flags)
            if kind == 1:
                container = self._owner_container(1, a, 0, 0)
                if container is None:
                    return -1
                records = [(1, a, 0, 0, i, stack, 5) for i, stack in enumerate(container.items)]
            else:
                from ..block_behavior import container_view
                view = container_view(a, b, c)
                if view is not None:
                    records = self._block_slots(view, (a, b, c), face)
                else:
                    from ..minecart import container_minecarts_at
                    carts = container_minecarts_at(self.server, a, b, c)
                    if not carts:
                        return -1
                    cart = carts[0]
                    records = [(1, cart.entity_id, 0, 0, i, stack, 5) for i, stack in enumerate(cart.container.items)]
            n = 0
            for okind, oa, ob, oc, slot, stack, flags in records[:cap]:
                empty = stack is None or stack.is_empty
                base = n * 9
                out[base] = okind
                out[base + 1] = oa
                out[base + 2] = ob
                out[base + 3] = oc
                out[base + 4] = slot
                out[base + 5] = 0 if empty else self._item_key(stack)
                out[base + 6] = 0 if empty else stack.count
                out[base + 7] = 64 if empty else stack.max_stack_size
                out[base + 8] = flags
                n += 1
            return n
        except Exception:
            logger.exception("native engine: container read failed")
            return -1

    @staticmethod
    def _block_slots(view, pos, face):
        items = view.items
        if getattr(view, "type", "") in FURNACES and len(items) >= 3:
            # AbstractFurnaceBlockEntity.getSlotsForFace
            records = []
            for slot in {0: [2, 1], 1: [0], 6: [0, 1, 2]}.get(face, [1]):
                stack = items[slot]
                if slot == 2:
                    flags = 4                           # result: take only
                elif slot == 1:
                    flags = 2                           # fuel: fuel items only; empty buckets come out downwards
                    if face == 0 and stack is not None and not stack.is_empty \
                            and stack.item_id in ("minecraft:bucket", "minecraft:water_bucket"):
                        flags |= 4
                else:
                    flags = 1 | 4
                records.append((0, pos[0], pos[1], pos[2], slot, stack, flags))
            return records
        if getattr(view, "type", "") == "crafter":
            # CrafterBlockEntity.canPlaceItem: every slot, checked per item (disabled slots, spreading)
            return [(0, pos[0], pos[1], pos[2], slot, items[slot], 2 | 4) for slot in range(len(items))]
        if getattr(view, "type", "") == "shulker_box":
            # ShulkerBoxBlockEntity.canPlaceItemThroughFace: every slot, checked per item
            return [(0, pos[0], pos[1], pos[2], slot, items[slot], 2 | 4) for slot in range(len(items))]
        if getattr(view, "type", "") == "brewing_stand" and len(items) >= 5:
            # BrewingStandBlockEntity.getSlotsForFace / canPlaceItem / canTakeItemThroughFace
            records = []
            for slot in {1: [3], 0: [0, 1, 2, 3], 6: [0, 1, 2, 3, 4]}.get(face, [0, 1, 2, 4]):
                stack = items[slot]
                flags = 2                                   # checked per item (and empty bottle slots)
                if slot != 3 or (stack is not None and not stack.is_empty and stack.item_id == "minecraft:glass_bottle"):
                    flags |= 4
                records.append((0, pos[0], pos[1], pos[2], slot, stack, flags))
            return records
        owner_of = getattr(view, "owner_of", None)
        records = []
        for index in range(len(items)):
            if owner_of is not None:
                (ox, oy, oz), slot = owner_of(index)
            else:
                (ox, oy, oz), slot = pos, index
            records.append((0, ox, oy, oz, slot, items[index], 1 | 4))
        return records

    def _cb_can_place(self, kind, a, b, c, slot, item, face):
        try:
            proto = self._item_proto[item]
            container = self._owner_container(kind, a, b, c)
            return 1 if proto is not None and slot_accepts_through_face(container, slot, proto) else 0
        except Exception:
            return 0

    def _cb_take(self, kind, a, b, c, slot, count):
        try:
            container = self._owner_container(kind, a, b, c)
            if container is None:
                return
            stack = container.items[slot]
            if stack is None or stack.is_empty:
                return
            stack.count -= count
            if stack.count <= 0:
                container.items[slot] = None
        except Exception:
            logger.exception("native engine: hopper take failed")

    def _cb_give(self, kind, a, b, c, slot, item, count):
        try:
            container = self._owner_container(kind, a, b, c)
            proto = self._item_proto[item] if 0 < item < len(self._item_proto) else None
            if container is None or proto is None:
                return
            existing = container.items[slot]
            if existing is None or existing.is_empty:
                stack = proto.copy()
                stack.count = count
                container.items[slot] = stack
            else:
                existing.count += count
        except Exception:
            logger.exception("native engine: hopper give failed")

    def _cb_compost(self, item):
        proto = self._item_proto[item] if 0 < item < len(self._item_proto) else None
        if proto is None:
            return 0.0
        from ..composter import compost_chance
        return compost_chance(proto.item_id)

    def _cb_pickup(self, kind, a, b, c):
        """HopperBlockEntity.addItem(container, ItemEntity) for the items in the suck area."""
        try:
            from ..inventory import ItemStack
            manager = getattr(self.server, "entity_manager", None)
            if manager is None:
                return 0
            if kind == 1:
                cart = manager.get_entity(a)
                container = getattr(cart, "container", None)
                if container is None:
                    return 0
                (x0, y0, z0), (x1, y1, z1) = cart.bounding_box()
                box = (x0 - 0.25, y0, z0 - 0.25, x1 + 0.25, y1, z1 + 0.25)
            else:
                from ..block_behavior import container_manager
                container = container_manager.get_container(a, b, c)
                if container is None:
                    return 0
                box = (a, b + 0.6875, c, a + 1, b + 2, c + 1)       # Hopper.SUCK shape
            absorbed = False
            for entity in manager.list_entities():
                if entity.kind != "item" or not getattr(entity, "alive", True):
                    continue
                if not (box[0] <= entity.x < box[3] and box[1] <= entity.y < box[4] and box[2] <= entity.z < box[5]):
                    continue
                item_name = getattr(entity, "item_name", None) or entity.metadata.get("item_name")
                remaining = int(getattr(entity, "count", entity.metadata.get("count", 1)))
                held = entity.item_stack() if hasattr(entity, "item_stack") else ItemStack(item_name, 1)
                max_size = held.max_stack_size
                from ..block_behavior import container_may_place
                if not container_may_place(container, 0, held.item_id):
                    continue
                for index, stack in enumerate(container.items):
                    if remaining <= 0:
                        break
                    if stack is None or stack.is_empty:
                        put = min(remaining, max_size)
                        container.items[index] = held.copy()
                        container.items[index].count = put
                        remaining -= put
                    elif stack.can_stack_with(held) and stack.count < max_size:
                        put = min(remaining, max_size - stack.count)
                        stack.count += put
                        remaining -= put
                if remaining <= 0:
                    entity.alive = False
                    entity.count = 0
                    absorbed = True
                else:
                    entity.count = remaining
                    entity.metadata["count"] = remaining
            return 1 if absorbed else 0
        except Exception:
            logger.exception("native engine: hopper pickup failed")
            return 0

    # ------------------------------------------------------------------ steps

    def tick(self):
        lib = self.lib
        lib.vrs_tick()
        skipped = lib.vrs_skipped_updates()
        if skipped != self._skipped_updates:
            logger.warning(f"Too many chained neighbor updates. Skipped {skipped - self._skipped_updates} updates")
            self._skipped_updates = skipped
        hoppers = self._hopper_positions()
        if hoppers:
            arr = (ctypes.c_int32 * (len(hoppers) * 3))(*chain.from_iterable(hoppers))
            lib.vrs_tick_hoppers(arr, len(hoppers))
            counted = self._drain(lib.vrs_drain_hopper_counted, 3)
            if counted:
                from .. import hopper_counter
                for color, key, count in counted:
                    proto = self._item_proto[key] if 0 < key < len(self._item_proto) else None
                    if proto is not None:
                        hopper_counter.add(self.server, color, proto.item_id, count)
        try:
            from ..minecart import hopper_minecarts
            carts = hopper_minecarts(self.server)
        except Exception:
            carts = []
        if carts:
            n = len(carts)
            ids = (ctypes.c_int32 * n)(*[c.entity_id for c in carts])
            xyz = (ctypes.c_double * (3 * n))(*chain.from_iterable((c.x, c.y, c.z) for c in carts))
            enabled = (ctypes.c_uint8 * n)(*[1 if c.enabled else 0 for c in carts])
            lib.vrs_tick_hopper_minecarts(ids, xyz, enabled, n)
        self._finish_step()

    def _hopper_positions(self) -> list:
        try:
            from ..block_behavior import container_manager
        except Exception:
            return []
        return [pos for pos, c in container_manager.containers.items() if c.type == "hopper"]

    def on_block_change(self, x: int, y: int, z: int, old_block, new_block, by_player: bool = True,
                        flags: int = 3):
        old, new = int(old_block or 0), int(new_block or 0)
        storage = getattr(self.server, "world_storage", None)
        if storage is not None:
            chunk = storage.load_generated_chunk(int(x) >> 4, int(z) >> 4)
            if chunk is not None:
                new = int(chunk[int(y) + 64][int(z) & 15][int(x) & 15])
        self.lib.vrs_block_changed(int(x), int(y), int(z), old, new, 1 if by_player else 0, int(flags))
        self._finish_step()

    def mirror_block(self, x: int, y: int, z: int, state: int):
        self.lib.vrs_mirror_block(int(x), int(y), int(z), int(state))

    def invalidate_chunk(self, cx: int, cz: int):
        self.lib.vrs_invalidate_chunk(int(cx), int(cz))

    def on_container_changed(self, x: int, y: int, z: int):
        self.lib.vrs_container_changed(int(x), int(y), int(z))
        self._finish_step()

    def on_player_interact(self, x: int, y: int, z: int, player) -> bool:
        storage = getattr(self.server, "world_storage", None)
        state = self.lib.vrs_get_block(int(x), int(y), int(z))
        if name_of(state) == "minecraft:redstone_wire" and _holds_placeable_item(player):
            return False
        handled = bool(self.lib.vrs_use(int(x), int(y), int(z)))
        self._finish_step_by((int(x), int(y), int(z)), player)
        return handled

    def on_lightning_strike(self, x: int, y: int, z: int):
        """LightningBolt.powerLightningRod: the bolt struck the block at (x, y, z)."""
        self.lib.vrs_lightning_strike(int(x), int(y), int(z))
        self._finish_step()

    def on_projectile_hit(self, x: int, y: int, z: int, power: int, ticks: int):
        """TargetBlock.onProjectileHit with the strength of the hit"""
        self.lib.vrs_projectile_hit(int(x), int(y), int(z), int(power), int(ticks))
        self._finish_step()

    def on_sculk_activate(self, x: int, y: int, z: int, power: int, frequency: int) -> bool:
        """SculkSensorBlock.activate: a vibration arrived. False when the sensor was not inactive."""
        done = self.lib.vrs_sculk_activate(int(x), int(y), int(z), int(power), int(frequency))
        self._finish_step()
        return bool(done)

    def signal_at(self, x: int, y: int, z: int, direction: str) -> int:
        """Level.getSignal(pos, direction)"""
        return self.lib.vrs_signal(int(x), int(y), int(z), DIR_NAMES.index(direction))

    def on_shriek(self, x: int, y: int, z: int) -> bool:
        """SculkShriekerBlockEntity.shriek. False when it already shrieks."""
        done = self.lib.vrs_shriek(int(x), int(y), int(z))
        self._finish_step()
        return bool(done)

    def on_entity_move(self, x: int, y: int, z: int, entity=None):
        self.lib.vrs_entity_inside(int(x), int(y), int(z))
        if self.lib.vrs_pending_changes():
            self._finish_step_by((int(x), int(y), int(z)), entity)

    def _finish_step_by(self, pos, entity):
        """Finish a step that ``entity`` started by using the block at ``pos``."""
        self._actor = (pos, entity)
        try:
            self._finish_step()
        finally:
            self._actor = None

    # ---------------------------------------------------------------- outputs

    def _drain(self, fn, width):
        buf = self._buf
        cap = len(buf) // width
        rows = []
        while True:
            n = fn(buf, cap)
            rows.extend(tuple(buf[k * width:(k + 1) * width]) for k in range(n))
            if n < cap:
                return rows

    @property
    def update_errors(self) -> int:
        return self.lib.vrs_update_errors()

    def _last_error(self):
        pos, text = (ctypes.c_int32 * 3)(), ctypes.create_string_buffer(256)
        self.lib.vrs_last_update_error(pos, text, len(text))
        return tuple(pos), text.value.decode("utf-8", "replace")

    def _finish_step(self):
        self._log_errors()
        lib = self.lib
        events = self._game_events
        for kind, x, y, z, a, b in self._drain(lib.vrs_drain_effects, 6):
            pos = (x, y, z)
            if kind == FX_DROP:
                self.pending_effects.append(("drop", {"pos": pos, "state": a}))
            elif kind == FX_SOUND:
                self.pending_effects.append(("sound", {"pos": pos, "sound": SOUNDS.get(a, ""), "pitch": b / 100.0}))
            elif kind == FX_NOTE:
                self.pending_effects.append(("note", {"x": x, "y": y, "z": z, "note": a}))
            elif kind == FX_BURNOUT:
                self.pending_effects.append(("torch_burnout", {"pos": pos}))
            elif kind == FX_PRIME_TNT:
                manager = getattr(self.server, "entity_manager", None)
                if manager is not None:
                    manager.create_tnt(x + 0.5, y, z + 0.5)
            elif kind == FX_GAME_EVENT:
                events.append((pos, GAME_EVENTS[a], b if b >= 0 else None))
            elif kind == FX_SHRIEKER_RESPOND:
                self.pending_effects.append(("shrieker_respond", {"pos": pos, "can_summon": bool(a)}))
            elif kind == FX_CRAFT:
                self.pending_effects.append(("craft", {"pos": pos}))
            elif kind == FX_DISPENSE:
                self._dispense({"pos": pos, "facing": DIR_NAMES[a] if 0 <= a < 6 else "north",
                                "block": "minecraft:dropper" if b else "minecraft:dispenser"})
        for x, y, z, block_id, event, param in self._drain(lib.vrs_drain_actions, 6):
            self.block_actions.append(((x, y, z), self._block_names.get(block_id, "minecraft:air"), event, param))
        for kind, a, b, c in self._drain(lib.vrs_drain_hopper_changes, 4):
            if kind == 0:
                self.pending_effects.append(("container_changed", {"pos": (a, b, c)}))
            else:
                self.pending_effects.append(("container_changed", {"entity_id": a}))
        changes = self._drain(lib.vrs_drain_changes, 4)
        if changes:
            self._apply_changes(changes)
        if events:
            from .. import vibrations
            self._game_events = []
            vibrations.post_block_events(self.server, events, self._actor)

    def _apply_changes(self, changes):
        storage = getattr(self.server, "world_storage", None)
        final: dict = {}
        for x, y, z, state in changes:
            final[(x, y, z)] = state
        if storage is not None:
            chunks: dict = {}
            for (x, y, z), state in final.items():
                key = (x >> 4, z >> 4)
                chunk = chunks.get(key)
                if chunk is None:
                    chunk = storage.load_generated_chunk(*key)
                    if chunk is None:
                        continue
                    chunks[key] = chunk
                chunk[y + 64][z & 15][x & 15] = state
            for (cx, cz), chunk in chunks.items():
                storage.save_generated_chunk(cx, cz, chunk)
        states = [(x, y, z, s) for (x, y, z), s in final.items()]
        self.visual_updates.extend(states)
        from ..block_index import changed
        changed(self.server, states)
        from ..fluids import notify
        notify(self.server, list(final))

    def drain_block_actions(self) -> list:
        actions, self.block_actions = self.block_actions, []
        return actions

    def _dispense(self, payload):
        from ..block_behavior import container_manager
        from .core import VEC
        x, y, z = payload["pos"]
        container = container_manager.get_container(x, y, z)
        if container is None:
            return
        for index, stack in enumerate(container.items):
            if stack is None or stack.is_empty:
                continue
            item_name = stack.item_id
            dispensed = stack.copy()
            stack.count -= 1
            if stack.count <= 0:
                container.items[index] = None
            dx, dy, dz = VEC.get(payload.get("facing") or "north", (0, 0, -1))
            launched = False
            manager = getattr(self.server, "entity_manager", None)
            if manager is not None:
                from ..arrows import dispense, is_arrow
                if is_arrow(item_name) and payload.get("block") == "minecraft:dispenser":
                    entity, launched = dispense(self.server, (x, y, z), (dx, dy, dz), dispensed), True
                else:
                    entity = manager.create_item(x + 0.5 + dx * 0.7, y + 0.5 + dy * 0.7 - 0.15, z + 0.5 + dz * 0.7,
                                                 item_name=item_name, count=1, stack=dispensed)
                    entity.vx, entity.vy, entity.vz = dx * 0.2, 0.1 + dy * 0.2, dz * 0.2
                self.pending_effects.append(("entity_spawn", {"entity_id": entity.entity_id}))
            sound = {"pos": (x, y, z), "sound": "minecraft:block.dispenser.dispense"}
            if launched:
                sound |= {"sound": "minecraft:block.dispenser.launch", "pitch": 1.2}
            self.pending_effects.append(("sound", sound))
            self.lib.vrs_container_changed(x, y, z)
            return
        self.pending_effects.append(("sound", {"pos": (x, y, z), "sound": "minecraft:block.dispenser.fail"}))
        self._game_events.append(((x, y, z), "block_activate", None))

    # ------------------------------------------------------------ persistence

    def save(self):
        self.lib.vrs_finish_pistons()
        self._finish_step()
        path = self._ticks_path()
        if path is None:
            return
        index_names = {}
        ticks = []
        for x, y, z, block, delay, priority in self._drain_export(self.lib.vrs_export_ticks, 6):
            name = index_names.get(block)
            if name is None:
                name = index_names[block] = self._index_name(block)
            ticks.append([[x, y, z], name, delay, priority])
        comparators = [[[x, y, z], v] for x, y, z, v in self._drain_export(self.lib.vrs_export_comparators, 4)]
        sculk = [[[x, y, z], v] for x, y, z, v in self._drain_export(self.lib.vrs_export_sculk, 4)]
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"ticks": ticks, "comparators": comparators, "sculk": sculk}, f)
            os.replace(path + ".tmp", path)
        except OSError as e:
            logger.warning(f"Could not save scheduled redstone ticks: {e}")

    def _drain_export(self, fn, width):
        count = max(self.lib.vrs_tick_count(), 1) + 4096
        buf = (ctypes.c_int32 * (count * width))()
        n = fn(buf, count)
        return [tuple(buf[k * width:(k + 1) * width]) for k in range(n)]

    def _index_name(self, block_index: int) -> str:
        if not hasattr(self, "_index_to_name"):
            from ..chunk_io import _find_blocks_json
            with open(_find_blocks_json(), "r", encoding="utf-8") as f:
                self._index_to_name = ["minecraft:" + b["name"] for b in json.load(f)]
        return self._index_to_name[block_index] if 0 <= block_index < len(self._index_to_name) else ""

    def _load_ticks(self):
        path = self._ticks_path()
        if path is None or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for pos, block, delay, priority in data.get("ticks", []):
            index = self.lib.vrs_block_index(str(block).encode("utf-8"))
            if index >= 0:
                self.lib.vrs_schedule_tick(int(pos[0]), int(pos[1]), int(pos[2]), index, max(1, int(delay)),
                                           int(priority))
        for pos, value in data.get("comparators", []):
            self.lib.vrs_set_comparator(int(pos[0]), int(pos[1]), int(pos[2]), int(value))
        for pos, value in data.get("sculk", []):
            self.lib.vrs_set_sculk_frequency(int(pos[0]), int(pos[1]), int(pos[2]), int(value))

    def comparator_outputs(self) -> dict:
        return {(x, y, z): v for x, y, z, v in self._drain_export(self.lib.vrs_export_comparators, 4)}

    def get_status(self) -> dict:
        return {"scheduled_ticks": self.lib.vrs_tick_count(), "moving_pistons": self.lib.vrs_moving_count(),
                "native": True}


def _plate_count(server, x, y, z, mode) -> int:
    """Entities on a pressure plate (mode 0 any, 1 living only, 2 weighted: items count by stack size)."""
    count = 0
    for player in server.get_online_players() if hasattr(server, "get_online_players") else ():
        if getattr(player, "gamemode", "") == "spectator" or getattr(player, "_dead", False):
            continue
        if x - 0.3 < player.x < x + 1.3 and z - 0.3 < player.z < z + 1.3 and y - 0.1 <= player.y < y + 0.3:
            count += 1
    manager = getattr(server, "entity_manager", None)
    if manager is not None:
        for entity in manager.list_entities():
            if mode == 1 and entity.kind != "mob":
                continue
            if x <= entity.x < x + 1 and z <= entity.z < z + 1 and y - 0.1 <= entity.y < y + 0.3:
                count += int(entity.metadata.get("count", 1)) if entity.kind == "item" else 1
    return count


def create_engine(server):
    """The native engine when it can be loaded, the Python reference engine otherwise.

    Both support every 生电 switch (world/tech_features.py), so switching one
    off no longer forces the Python engine.
    """
    if load_library() is not None:
        try:
            return NativeRedstoneEngine(server)
        except Exception:
            logger.exception("Native engine failed to start; using the Python engine")
    return RedstoneEngine(server)
