"""Mobs saved with the world, in the vanilla format (EntityStorage): entities/r.X.Z.mca, one compound per chunk with
``Position`` and ``Entities``. With region-file-format=linear the files are .linear like the block regions.

Mobs exist while their chunk is near a player or at the world spawn; the rest is on disk. Entities PyMC does not know
(an imported villager, ...) stay in the file untouched. Items, minecarts and TNT are not saved here.
"""

from __future__ import annotations

import logging
import math
import os
import shutil

from protocol.nbt import NbtByte, NbtIntArray, decode_nbt, encode_nbt

from .entity_nbt import load_mob, save, uuid_from_nbt
from .storage import AnvilRegion, LinearRegion

logger = logging.getLogger("PyMC.世界")

UPDATE_INTERVAL = 20
SPAWN_RADIUS = 2                # spawnChunkRadius: these chunks are always active
DATA_VERSION = 3955


def _give_bow(tag: dict) -> None:
    """Skeletons saved before PyMC had equipment have no bow, but they shot arrows."""
    if str(tag.get("id")) in ("minecraft:skeleton", "minecraft:stray", "minecraft:bogged") \
            and tag.get("HandItems") == [{}, {}]:
        tag["HandItems"] = [{"id": "minecraft:bow", "count": 1}, {}]


class EntityStorage:
    def __init__(self, server):
        self.server = server
        storage = server.world_storage
        self.directory = storage.world_dir / "entities"
        self._class, self._suffix = storage._region_class, storage._region_suffix
        self._other = (AnvilRegion, ".mca") if self._class is LinearRegion else (LinearRegion, ".linear")
        self._regions: dict = {}            # (rx, rz) -> region, or None when there is no file
        self._dirty: set = set()
        self.active: dict = {}              # chunk -> entities PyMC does not know (NBT)
        self._filled: set = set()           # chunks that have something on disk
        self._unreadable: set = set()       # chunks whose data is left alone

    # ------------------------------------------------------------- files

    def _path(self, key, suffix=None):
        return self.directory / f"r.{key[0]}.{key[1]}{suffix or self._suffix}"

    def _region(self, key):
        if key not in self._regions:
            path, reader, region = self._path(key), self._class, None
            if not path.exists():                       # region-file-format was changed
                path, reader = self._path(key, self._other[1]), self._other[0]
            if path.exists():
                try:
                    size = path.stat().st_size
                    with open(path, "rb"):              # AnvilRegion.read only logs what it cannot read
                        region = reader.read(str(path))
                    if getattr(region, "skipped_chunks", 0) or (reader is AnvilRegion and 0 < size < 8192):
                        shutil.copy2(path, str(path) + ".corrupt")
                        logger.error("Parts of the entities in %s are unreadable; kept a copy as %s.corrupt",
                                     path.name, path.name)
                    if reader is not self._class:
                        converted = self._class()
                        converted.chunks, converted.timestamps = list(region.chunks), list(region.timestamps)
                        converted.write(str(self._path(key)))
                        os.replace(path, str(path) + ".bak")
                        region = converted
                except Exception as e:
                    # moved away: writing a new file here must not destroy it
                    logger.error("Failed to load entities (%s): %s; kept as %s.corrupt", path.name, e, path.name)
                    os.replace(path, str(path) + ".corrupt")
            self._regions[key] = region
        return self._regions[key]

    def _read(self, chunk) -> list:
        region = self._region((chunk[0] >> 5, chunk[1] >> 5))
        data = region.get_chunk((chunk[1] & 31) * 32 + (chunk[0] & 31)) if region is not None else None
        if not data:
            return []
        self._filled.add(chunk)
        try:
            root, _ = decode_nbt(bytes(data))
            entities = [e for e in root.get("Entities", []) if isinstance(e, dict)]
            if "PymcEquipment" not in root:
                for tag in entities:
                    _give_bow(tag)
            return entities
        except Exception as e:
            logger.error("Failed to read the entities of chunk %s: %s", chunk, e)
            self._unreadable.add(chunk)
            return []

    def _write(self, chunk, entities: list) -> None:
        if chunk in self._unreadable or (not entities and chunk not in self._filled):
            return
        key = (chunk[0] >> 5, chunk[1] >> 5)
        region = self._region(key)
        if region is None:
            region = self._regions[key] = self._class()
        index = (chunk[1] & 31) * 32 + (chunk[0] & 31)
        if entities:
            data = encode_nbt({"DataVersion": DATA_VERSION, "PymcEquipment": NbtByte(1), "Entities": entities,
                               "Position": NbtIntArray(list(chunk))}, root_name="")
            self._filled.add(chunk)
        else:
            data = None
            self._filled.discard(chunk)
        if region.get_chunk(index) != data:
            region.set_chunk(index, data)
            self._dirty.add(key)

    # ------------------------------------------------------------- chunks

    def _wanted(self) -> set:
        x, _, z = (int(v) for v in self.server.spawn_position)
        cx, cz = x >> 4, z >> 4
        reach = range(-SPAWN_RADIUS, SPAWN_RADIUS + 1)
        wanted = {(cx + dx, cz + dz) for dx in reach for dz in reach}
        for player in self.server.get_online_players():
            wanted.update(player.loaded_chunks)
        return wanted

    def _load(self, chunk) -> None:
        unknown = self.active[chunk] = []
        for tag in self._read(chunk):
            if self.create(tag) is None and not self.exists(uuid_from_nbt(tag.get("UUID"))):
                unknown.append(tag)

    def exists(self, wanted) -> bool:
        return wanted is not None and any(mob.uuid_value == wanted
                                          for mob in self.server.entity_manager.of_kind("mob"))

    def create(self, tag: dict):
        """The mob of an entity compound, or None: not one of PyMC's mobs, unreadable, or its UUID is taken."""
        from .entities import MOB_PROFILES, MobEntity
        kind = str(tag.get("id", "")).split(":")[-1]
        if kind not in MOB_PROFILES:
            return None
        if self.exists(uuid_from_nbt(tag.get("UUID"))):
            return None
        mob = MobEntity(self.server.get_next_entity_id(), 0.0, 0.0, 0.0, kind)
        try:
            load_mob(mob, tag)
        except (ValueError, TypeError, OverflowError) as e:
            logger.warning("Skipped an unreadable %s: %s", kind, e)
            return None
        self.server.entity_manager.add_entity(mob)
        return mob

    def _by_chunk(self) -> dict:
        chunks: dict = {}
        for mob in self.server.entity_manager.of_kind("mob"):
            chunks.setdefault((math.floor(mob.x) >> 4, math.floor(mob.z) >> 4), []).append(mob)
        return chunks

    @staticmethod
    def _tag(mob) -> dict:
        return {"id": "minecraft:" + mob.mob_type, **save(mob)}

    def update(self) -> None:
        """Load the mobs of chunks that came into range, save and remove the ones of chunks that left it."""
        wanted = self._wanted()
        for chunk in wanted - self.active.keys():
            self._load(chunk)
        mobs = self._by_chunk()
        gone = self.active.keys() - wanted
        for chunk in gone | (mobs.keys() - wanted):
            self._store(chunk, mobs.get(chunk, ()))
            self.active.pop(chunk, None)
            for mob in mobs.get(chunk, ()):
                self.server.entity_manager.remove_entity(mob.entity_id)

    def _store(self, chunk, mobs) -> None:
        # a mob that walked out of range joins what that chunk already has on disk
        others = self.active[chunk] if chunk in self.active else self._read(chunk)
        self._write(chunk, others + [self._tag(mob) for mob in mobs])

    def save(self) -> None:
        mobs = self._by_chunk()
        for chunk in self.active:
            self._store(chunk, mobs.get(chunk, ()))
        self.flush()

    def flush(self) -> None:
        for key in list(self._dirty):
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                region, path = self._regions[key], self._path(key)
                if region.chunk_count:
                    region.write(str(path))
                else:                                   # the writers skip a region without chunks
                    path.unlink(missing_ok=True)
                self._dirty.discard(key)
            except Exception as e:
                logger.error("Failed to save entities (%s): %s", key, e)
        used = {(x >> 5, z >> 5) for x, z in self.active}
        for key in [k for k in self._regions if k not in used and k not in self._dirty]:
            del self._regions[key]
            self._filled = {c for c in self._filled if (c[0] >> 5, c[1] >> 5) != key}
