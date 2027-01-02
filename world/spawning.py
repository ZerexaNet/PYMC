# ============================================================
# PyMC - natural mob spawning and despawning
#
# NaturalSpawner of vanilla 1.21.1, for the mobs the server has:
#   * which mob spawns comes from the biome (world/data/biome_spawns.json: weights and group sizes). A pick that
#     PyMC does not have yet (witch, fox, ...) spawns nothing, so the shares of the others stay right;
#   * monsters try a random height between the bottom of the world and the surface, so they also spawn in caves.
#     They need block light 0 and, by chance, a sky light of 0 to 7; never in peaceful;
#   * animals spawn on grass (some also on snow, sand, ...) in light 9 or more;
#   * groups walk up to 5 blocks per step from the first position, at most 4 to 8 mobs per attempt;
#   * not within 24 blocks of a player or of the world spawn, nor further than 128 from every player;
#   * caps: 70 monsters and 10 animals per 289 chunks around the players, and per player nearby;
#   * despawn: a monster with no player within 128 blocks is removed, further than 32 blocks from every player
#     with a small chance. Animals (Animal.removeWhenFarAway) and mobs with PersistenceRequired stay;
#     world/entity_storage.py puts the mobs of chunks that nobody is near on disk.
#
# Differences: vanilla tries every chunk every tick, PyMC some chunks every 10 ticks, of those that are in
# memory in decoded form. World generation does not place animals here, so they try the surface more often than
# vanilla's 400 ticks. No spawn costs, no structures. The light comes from world.lighting (per chunk).
# ============================================================

from __future__ import annotations

import json
import math
import random
from functools import cache
from pathlib import Path

from . import animals, cat, monsters, slime
from .blocks import AIR, GRASS_BLOCK

HOSTILE = ("zombie", "skeleton", "creeper", "spider", "husk", "stray", "bogged", "zombie_villager", "slime",
           "enderman")
PASSIVE = ("pig", "cow", "sheep", "chicken", "rabbit", "wolf", "horse", "donkey", "mooshroom", "polar_bear", "goat",
           "fox", "llama", "parrot", "panda")
# block tags rabbits_spawnable_on, wolves_spawnable_on, goats_spawnable_on and foxes_spawnable_on, next to the grass block
OWN_GROUND = {"rabbit": ("snow", "snow_block", "sand"), "wolf": ("snow", "snow_block", "coarse_dirt", "podzol"),
              "goat": ("stone", "snow", "snow_block", "packed_ice", "gravel"),
              "fox": ("snow", "snow_block", "podzol", "coarse_dirt")}
ICE = ("ice", "frosted_ice")                        # only polar bears spawn on it, and only where the sea is frozen
CATEGORIES = {"hostile": "monster", "passive": "creature"}

SPAWN_INTERVAL = 10         # ticks between spawn cycles
DESPAWN_INTERVAL = 200      # ticks between despawn checks
ATTEMPTS = {"hostile": 144, "passive": 6}       # tries per player and cycle, each in a random chunk
MIN_DISTANCE = 24.0         # no spawns closer than this to any player
CHUNK_RADIUS = 8            # chunks around a player that count and spawn mobs
FULL_AREA = 17 * 17         # the chunks a cap is for
MAX_CLUSTER = {"wolf": 8, "horse": 6, "donkey": 6, "llama": 6}      # Mob.getMaxSpawnClusterSize; the others: 4
HOSTILE_CAP = 70
PASSIVE_CAP = 10
DESPAWN_FAR = 128.0         # removed at once beyond this
DESPAWN_SOFT = 32.0         # hostile mobs beyond this may be removed
DESPAWN_CHANCE = 0.25       # chance per check for a hostile mob beyond DESPAWN_SOFT
CHUNK_LIGHT_TTL = 200       # ticks a chunk's light is reused for
CHUNK_LIGHT_LIMIT = 256


@cache
def _biome_table() -> dict:
    path = Path(__file__).resolve().parent / "data" / "biome_spawns.json"
    return json.loads(path.read_text(encoding="utf-8"))


def pick_spawn(category: str, biome: str | None, rng) -> tuple[str, int] | None:
    """A mob of the biome by weight and the size of its group. None when nothing spawns in the biome.
    Chunks without biomes count as plains."""
    entries = _biome_table().get((biome or "plains").removeprefix("minecraft:"), {}).get(CATEGORIES[category])
    if not entries:
        return None
    roll = rng.randrange(sum(entry[1] for entry in entries))
    for name, weight, low, high in entries:
        roll -= weight
        if roll < 0:
            return name, rng.randint(low, high)
    return None


def finalize_spawn(mob, rng=random, group: dict | None = None, server=None) -> None:
    """Mob.finalizeSpawn, for mobs that do not come from breeding or saved data. ``group`` is shared by the mobs
    of one group."""
    group = {} if group is None else group
    animals.finalize_spawn(mob, rng, group, server)
    monsters.finalize_spawn(mob, rng, group, server)


# ------------------------------------------------------------ rules of a position

def monster_light_ok(sky_light: int, block_light: int, darkness: int, rng) -> bool:
    """Monster.isDarkEnoughToSpawn in the overworld. ``darkness`` is what the time and the weather take off the
    sky light."""
    if sky_light > rng.randrange(32) or block_light > 0:
        return False
    return max(block_light, sky_light - darkness) <= rng.randrange(8)


@cache
def _bad_places() -> tuple[frozenset[int], frozenset[int]]:
    """(states a mob does not spawn in though it could walk there, states with a full top it does not spawn on)"""
    from .chunk_io import STATE_ID_TO_BLOCK
    from .lighting import _light_tables
    from .random_ticks import _has_fluid
    emission = _light_tables()[1]
    inside, below = set(), set()
    for state, (name, _) in STATE_ID_TO_BLOCK.items():
        short = name.removeprefix("minecraft:")
        if (_has_fluid(state) or short.endswith(("_button", "_pressure_plate", "rail"))
                or short in ("lever", "redstone_wire", "redstone_torch", "redstone_wall_torch", "tripwire_hook",
                             "fire", "soul_fire", "wither_rose", "sweet_berry_bush", "powder_snow")):
            inside.add(state)
        if (short.endswith(("leaves", "glass")) or short in ("bedrock", "barrier", "magma_block", *ICE)
                or (emission[state] >= 14 and short != "jack_o_lantern")):
            below.add(state)
    return frozenset(inside), frozenset(below)


def _empty(state) -> bool:
    """NaturalSpawner.isValidEmptySpawnBlock"""
    return state is not None and _passable(state) and state not in _bad_places()[0]


@cache
def _can_stand_on(state: int) -> bool:
    """BlockState.isValidSpawn"""
    from .rs.blocks import is_face_sturdy
    return state not in _bad_places()[1] and is_face_sturdy(state, "up")


@cache
def _grounds(mob_type: str) -> frozenset[int]:
    from .chunk_io import STATE_ID_TO_BLOCK
    own = ("mycelium",) if mob_type == "mooshroom" else ("grass_block", *OWN_GROUND.get(mob_type, ()))
    names = {"minecraft:" + name for name in own}
    if mob_type == "parrot":
        from .parrot import _trees
        return _trees() | {state for state, (name, _) in STATE_ID_TO_BLOCK.items() if name in names}
    if mob_type == "ocelot":
        names |= {name for name, _ in STATE_ID_TO_BLOCK.values() if name.endswith("_leaves")}
    return frozenset(({GRASS_BLOCK} if "grass_block" in own else set()) | {state for state, (name, _) in STATE_ID_TO_BLOCK.items() if name in names})


@cache
def _ice() -> frozenset[int]:
    """Block tag polar_bears_spawnable_on_alternate"""
    from .chunk_io import STATE_ID_TO_BLOCK
    return frozenset(state for state, (name, _) in STATE_ID_TO_BLOCK.items() if name == "minecraft:ice")


def can_spawn(category: str, mob_type: str, feet: int | None, head: int | None, ground: int | None,
              biome: str | None = None) -> bool:
    """Whether the blocks at a position allow a mob of this kind (the light is a separate check)."""
    if mob_type == "ocelot":                        # among the monsters of the jungles; it fits under leaves
        return category == "hostile" and _empty(feet) and ground in _grounds("ocelot")
    if mob_type == "parrot":                        # on trees as well
        return category == "passive" and _empty(feet) and _empty(head) and ground in _grounds("parrot")
    if mob_type not in (HOSTILE if category == "hostile" else PASSIVE):
        return False
    if ground is None or not _empty(feet) or not _empty(head):
        return False
    if mob_type == "polar_bear" and (biome or "").endswith("frozen_ocean"):
        return ground in _ice()
    if not _can_stand_on(ground):
        return False
    return category == "hostile" or ground in _grounds(mob_type)


def _fits(server, x: int, y: int, z: int, mob_type: str) -> bool:
    """Level.noCollision for the big mobs; the others fit when the block and the one above are free."""
    side, height = {"spider": (1, 1), "slime": (1, 3), "enderman": (0, 3), "polar_bear": (1, 2), "horse": (1, 2),
                    "donkey": (1, 2), "panda": (1, 2)}.get(mob_type, (0, 0))
    around = range(-side, side + 1)
    return all(_passable(server.get_block_at(x + dx, y + dy, z + dz))
               for dy in range(height) for dx in around for dz in around)


# ------------------------------------------------------------ light of a chunk

def _chunk_light(server, cx: int, cz: int, stamp: int):
    """(sky, block) light arrays of a chunk, cached for CHUNK_LIGHT_TTL ticks."""
    cache = server.__dict__.setdefault("_spawn_light_cache", {})
    cached = cache.get((cx, cz))
    if cached is not None and stamp - cached[0] < CHUNK_LIGHT_TTL:
        return cached[1], cached[2]
    blocks = server.world_storage.load_generated_chunk(cx, cz)
    if blocks is None:
        return None
    from .lighting import compute_light
    sky, block = compute_light(blocks)
    if len(cache) >= CHUNK_LIGHT_LIMIT:
        cache.clear()
    cache[(cx, cz)] = (stamp, sky, block)
    return sky, block


def _light_at(server, x: int, y: int, z: int, stamp: int):
    """(block light, sky light) at a block position, or None when its chunk is not loaded."""
    chunk = _chunk_light(server, x >> 4, z >> 4, stamp)
    if chunk is None:
        return None
    index = (y + 64) * 256 + (z & 15) * 16 + (x & 15)
    sky, block = chunk
    return block[index], sky[index]


# ------------------------------------------------------------ spawning

def _passable(block_id) -> bool:
    from .entities import _is_passable
    return _is_passable(block_id)


def _surface(chunk, x: int, z: int) -> int:
    """Heightmap WORLD_SURFACE: one above the highest block of a column"""
    x, z = x & 15, z & 15
    for level in range(len(chunk) - 1, -1, -1):
        if chunk[level][z][x]:
            return level - 63
    return -64


def _nearest_squared(players, x: float, y: float, z: float) -> float:
    return min((p.x - x) ** 2 + (p.y - y) ** 2 + (p.z - z) ** 2 for p in players)


def _chunks_around(players) -> set[tuple[int, int]]:
    span = range(-CHUNK_RADIUS, CHUNK_RADIUS + 1)
    return {(math.floor(p.x) // 16 + dx, math.floor(p.z) // 16 + dz) for p in players for dx in span for dz in span}


class _Caps:
    """NaturalSpawner.SpawnState: how many mobs there are, in all and near each player (LocalMobCapCalculator)."""

    def __init__(self, server, players, area: int):
        self.players = players
        self.limits = {"hostile": HOSTILE_CAP, "passive": PASSIVE_CAP}
        self.total = dict.fromkeys(self.limits, 0)
        self.near = {category: [0] * len(players) for category in self.limits}
        self.area = area
        for mob in server.entity_manager.of_kind("mob"):
            category = mob.profile.get("category")
            if category in self.total and not getattr(mob, "persistent", False):
                self.add(category, math.floor(mob.x) >> 4, math.floor(mob.z) >> 4)

    def _close(self, cx: int, cz: int) -> list[int]:
        return [i for i, p in enumerate(self.players)
                if (cx * 16 + 8 - p.x) ** 2 + (cz * 16 + 8 - p.z) ** 2 < DESPAWN_FAR * DESPAWN_FAR]

    def add(self, category: str, cx: int, cz: int) -> None:
        self.total[category] += 1
        for i in self._close(cx, cz):
            self.near[category][i] += 1

    def full(self, category: str) -> bool:
        return self.total[category] >= self.limits[category] * self.area // FULL_AREA

    def allows(self, category: str, cx: int, cz: int) -> bool:
        return not self.full(category) and any(self.near[category][i] < self.limits[category]
                                               for i in self._close(cx, cz))


class _Cycle:
    """What the attempts of one spawn cycle share."""

    def __init__(self, server, players, chunks, stamp: int, rng):
        from .daylight_detector import _weather, sky_darken
        self.server, self.players, self.chunks, self.stamp, self.rng = server, players, chunks, stamp, rng
        rain, thunder = _weather(server)
        self.darkness = 10 if thunder else sky_darken(int(getattr(server, "world_time", 0)), rain, thunder)
        self.moon = monsters.moon_brightness(server)
        self.world_spawn = getattr(server, "spawn_position", None)

    def far_enough(self, x: float, y: float, z: float) -> bool:
        """isRightDistanceToPlayerAndSpawnPoint, and the 128 blocks of isValidSpawnPostitionForType"""
        nearest = _nearest_squared(self.players, x, y, z)
        if nearest <= MIN_DISTANCE ** 2 or nearest > DESPAWN_FAR ** 2:
            return False
        spawn = self.world_spawn
        return spawn is None or sum((a + 0.5 - b) ** 2 for a, b in zip(spawn, (x, y + 0.5, z))) >= MIN_DISTANCE ** 2

    def light_ok(self, category: str, mob_type: str, x: int, y: int, z: int) -> bool:
        if mob_type == "ocelot":                    # checkOcelotSpawnRules, and the sea level
            return y >= 63 and self.rng.randrange(3) != 0
        light = _light_at(self.server, x, y, z, self.stamp)
        if light is None:
            return False
        from .advancement_triggers import biome_at
        block_light, sky_light = light
        if category == "passive":                   # Animal.isBrightEnoughToSpawn
            return max(block_light, sky_light) > 8
        if mob_type == "slime":
            return slime.may_spawn(int(getattr(self.server, "seed", 0)), biome_at(self.server, x, y, z), x, y, z,
                                   max(block_light, sky_light - self.darkness), self.moon, self.rng)
        if mob_type == "husk" or mob_type == "stray":
            if not monsters.sees_sky(self.server, x, y, z):
                return False
        return monster_light_ok(sky_light, block_light, self.darkness, self.rng)

    def attempt(self, category: str, caps: _Caps, cx: int, cz: int) -> int:
        """NaturalSpawner.spawnCategoryForPosition from a random position of the chunk"""
        from .advancement_triggers import biome_at
        server, rng = self.server, self.rng
        chunk = server.world_storage.load_generated_chunk(cx, cz)
        if chunk is None:
            return 0
        x0, z0 = cx * 16 + rng.randrange(16), cz * 16 + rng.randrange(16)
        y = _surface(chunk, x0, z0)
        if category == "hostile":
            y = rng.randint(-64, y)
        elif _empty(server.get_block_at(x0, y - 1, z0)):
            y -= 1                                  # in the grass or the thin snow, not above it
        if not -63 <= y < 319 or not _passable(chunk[y + 64][z0 & 15][x0 & 15]):
            return 0
        spawned = 0
        for _ in range(3):
            x, z = x0, z0
            picked, group = None, {}
            size, step = math.ceil(rng.random() * 4.0), 0
            while step < size:
                step += 1
                x += rng.randrange(6) - rng.randrange(6)
                z += rng.randrange(6) - rng.randrange(6)
                if (x >> 4, z >> 4) not in self.chunks:
                    continue
                if not self.far_enough(x + 0.5, y, z + 0.5):
                    continue
                if picked is None:
                    picked = pick_spawn(category, biome_at(server, x, y, z), rng)
                    if picked is None:
                        break
                    size = picked[1]
                kind = picked[0]
                get = server.get_block_at
                if not (can_spawn(category, kind, get(x, y, z), get(x, y + 1, z), get(x, y - 1, z),
                                  biome_at(server, x, y, z) if kind == "polar_bear" else None)
                        and _fits(server, x, y, z, kind) and self.light_ok(category, kind, x, y, z)):
                    continue
                if caps.full(category):
                    return spawned
                mob = server.entity_manager.create_mob(x + 0.5, y, z + 0.5, mob_type=kind)
                mob.yaw = rng.random() * 360.0 - 180.0
                finalize_spawn(mob, rng, group, server)
                caps.add(mob.profile.get("category", category), x >> 4, z >> 4)
                spawned += 1
                if spawned >= MAX_CLUSTER.get(kind, 4):
                    return spawned
        return spawned


def _is_peaceful(server) -> bool:
    return str(getattr(server, "config", {}).get("difficulty", "easy")).lower() == "peaceful"


def run_spawning(server, tick_count: int) -> int:
    """One spawn cycle (every SPAWN_INTERVAL ticks). Returns how many mobs were spawned."""
    if tick_count % SPAWN_INTERVAL:
        return 0
    players = [p for p in server.get_online_players() if p.gamemode != "spectator"]
    if not players:
        return 0
    config = getattr(server, "config", {})
    enabled = {"hostile": config.get("spawn-monsters", True) and not _is_peaceful(server),
               "passive": config.get("spawn-animals", True)}
    around = _chunks_around(players)
    caps = _Caps(server, players, len(around))
    storage = getattr(server, "entity_storage", None)
    chunks = sorted(around if storage is None else around.intersection(storage.active))
    wanted = [category for category in ATTEMPTS if enabled[category] and not caps.full(category)]
    if not chunks or not wanted:
        return 0
    rng = random.Random(tick_count ^ (server.next_entity_id * 2654435761))
    decoded = getattr(server.world_storage, "decoded_chunks", None)
    if decoded is not None:                         # decode one more chunk per cycle, not dozens
        ready = decoded()
        others = [chunk for chunk in chunks if chunk not in ready]
        chunks = [chunk for chunk in chunks if chunk in ready] + ([rng.choice(others)] if others else [])
    cycle = _Cycle(server, players, frozenset(chunks), tick_count, rng)
    spawned = 0
    for category in wanted:
        for cx, cz in rng.choices(chunks, k=ATTEMPTS[category] * len(players)):
            if caps.allows(category, cx, cz):
                spawned += cycle.attempt(category, caps, cx, cz)
    return spawned


def run_despawning(server, tick_count: int) -> int:
    """Remove mobs that are too far from every player. Returns how many were removed."""
    if tick_count % DESPAWN_INTERVAL:
        return 0
    players = server.get_online_players()
    manager = server.entity_manager
    rng = random.Random(tick_count * 31 + server.next_entity_id)
    peaceful = _is_peaceful(server)
    removed = 0
    for mob in list(manager.of_kind("mob")):
        category = mob.profile.get("category")
        if peaceful and category == "hostile":      # Mob.checkDespawn: also the persistent ones
            manager.remove_entity(mob.entity_id)
            removed += 1
            continue
        stray = getattr(mob, "cat", None) is not None and cat.may_vanish(mob)
        if not players or not (category == "hostile" or stray) or getattr(mob, "persistent", False):
            continue
        nearest = min(math.hypot(p.x - mob.x, p.z - mob.z) for p in players)
        if nearest > DESPAWN_FAR or (nearest > DESPAWN_SOFT and rng.random() < DESPAWN_CHANCE):
            manager.remove_entity(mob.entity_id)
            removed += 1
    return removed
