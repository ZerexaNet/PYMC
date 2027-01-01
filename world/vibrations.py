"""Game events and vibrations (net.minecraft.world.level.gameevent, vibrations.VibrationSystem).

post() is Level.gameEvent: every sculk sensor in range may hear the event. The best candidate of a
game tick (nearest, then highest frequency) starts travelling on the next tick, one block per tick,
and then activates the sensor through the redstone engine. The block states, the 30 / 10 / 10 tick
phases and the comparator output are in the engines (world/rs/blocks.py SculkSensor).

Sculk shriekers listen the same way, but only to the click of a sensor that a player set off
(world/sculk_shrieker.py). That is why events carry the entity that caused them.

A vibration that is travelling when the server stops is lost (vanilla saves it in the block entity).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cache

from .block_index import ChunkBlockIndex
from .hopper_counter import game_time
from .sculk_shrieker import SHRIEKER

SENSOR = "minecraft:sculk_sensor"
CALIBRATED = "minecraft:calibrated_sculk_sensor"
SENSORS = (SENSOR, CALIBRATED)
RADIUS = {SENSOR: 8, CALIBRATED: 16, SHRIEKER: 8}   # VibrationUser.getListenerRadius
MAX_RADIUS = 16                                 # GameEvent.DEFAULT_NOTIFICATION_RADIUS

# VibrationSystem.VIBRATION_FREQUENCY_FOR_EVENT; also exactly the events of #minecraft:vibrations
FREQUENCY = {
    "step": 1, "swim": 1, "flap": 1,
    "projectile_land": 2, "hit_ground": 2, "splash": 2,
    "item_interact_finish": 3, "projectile_shoot": 3, "instrument_play": 3,
    "entity_action": 4, "elytra_glide": 4, "unequip": 4,
    "entity_dismount": 5, "equip": 5,
    "entity_interact": 6, "shear": 6, "entity_mount": 6,
    "entity_damage": 7,
    "drink": 8, "eat": 8,
    "container_close": 9, "block_close": 9, "block_deactivate": 9, "block_detach": 9,
    "container_open": 10, "block_open": 10, "block_activate": 10, "block_attach": 10, "prime_fuse": 10,
    "note_block_play": 10,
    "block_change": 11,
    "block_destroy": 12, "fluid_pickup": 12,
    "block_place": 13, "fluid_place": 13,
    "entity_place": 14, "lightning_strike": 14, "teleport": 14,
    "entity_die": 15, "explode": 15,
    **{f"resonate_{n}": n for n in range(1, 16)},
}
CLICKING = "sculk_sensor_tendrils_clicking"     # #minecraft:shrieker_can_listen; not a vibration for sensors
# #minecraft:ignore_vibrations_sneaking (item_interact_start is no vibration at all)
IGNORE_SNEAKING = frozenset({"hit_ground", "projectile_shoot", "step", "swim", "item_interact_finish"})

DIRECTIONS = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1),
              "west": (-1, 0, 0), "east": (1, 0, 0)}
OPPOSITE = {"down": "up", "up": "down", "north": "south", "south": "north", "west": "east", "east": "west"}
# SculkSensorBlock.RESONANCE_PITCH_BEND: note numbers by frequency
RESONANCE_NOTES = (0, 0, 2, 4, 6, 7, 9, 10, 12, 14, 15, 18, 19, 21, 22, 24)

VIBRATION_PARTICLE = 45                         # minecraft:vibration
PARTICLE_RANGE = 32.0                           # ServerLevel.sendParticles without the force flag

_INDEX = ChunkBlockIndex("sculk_sensor", RADIUS)


@dataclass
class Vibration:
    """VibrationInfo"""
    event: str
    distance: float
    source: tuple[float, float, float]
    entity: object = None


@dataclass
class VibrationData:
    """VibrationSystem.Data with its VibrationSelector"""
    current: Vibration | None = None
    delay: int = 0
    candidate: Vibration | None = None
    candidate_time: int = 0

    def add_candidate(self, vibration: Vibration, now: int) -> None:
        best = self.candidate
        if best is not None:
            if now != self.candidate_time or vibration.distance > best.distance:
                return
            if vibration.distance == best.distance and FREQUENCY.get(vibration.event, 0) <= FREQUENCY.get(best.event, 0):
                return
        self.candidate, self.candidate_time = vibration, now


@dataclass
class _Vibrations:
    """Per-server state: sensors and shriekers with a vibration, and packets for the next tick()."""
    data: dict = field(default_factory=dict)        # listener pos -> VibrationData
    particles: list = field(default_factory=list)   # (source, sensor pos, arrival ticks)
    sounds: list = field(default_factory=list)      # (pos, sound, pitch)
    shrieks: list = field(default_factory=list)     # pos


def _state_of(server) -> _Vibrations:
    return server.__dict__.setdefault("_vibrations", _Vibrations())


@cache
def _wool_names() -> tuple[frozenset[str], frozenset[str]]:
    from .hopper_counter import DYES
    return frozenset(f"minecraft:{dye}_wool" for dye in DYES), frozenset(f"minecraft:{dye}_carpet" for dye in DYES)


@cache
def _wool_states() -> tuple[frozenset[int], frozenset[int]]:
    """(#minecraft:occludes_vibration_signals: wool, #minecraft:dampens_vibrations: wool and carpets)"""
    from .chunk_io import STATE_ID_TO_BLOCK
    wool, carpets = _wool_names()
    occludes = frozenset(s for s, (name, _) in STATE_ID_TO_BLOCK.items() if name in wool)
    return occludes, occludes | {s for s, (name, _) in STATE_ID_TO_BLOCK.items() if name in carpets}


def _block(server, pos):
    from .chunk_io import STATE_ID_TO_BLOCK
    from .editing import get_world_block
    return STATE_ID_TO_BLOCK.get(get_world_block(server, *pos) or 0, ("minecraft:air", {}))


def _floor(point) -> tuple[int, int, int]:
    return math.floor(point[0]), math.floor(point[1]), math.floor(point[2])


def _center(pos) -> tuple[float, float, float]:
    return pos[0] + 0.5, pos[1] + 0.5, pos[2] + 0.5


def _f32(value: float) -> float:
    from .daylight_detector import f32
    return f32(value)


def _players(server) -> list:
    getter = getattr(server, "get_online_players", None)
    return getter() if getter is not None else []


def _chunk_loaded(players, cx: int, cz: int) -> bool:
    return any((cx, cz) in getattr(p, "loaded_chunks", ()) for p in players)


def redstone_strength(distance: float, radius: int) -> int:
    """VibrationSystem.getRedstoneStrengthForDistance"""
    return max(1, 15 - math.floor(15.0 / radius * distance))


# ----------------------------------------------------------------- emitting


def post_block_events(server, events, actor=None) -> None:
    """Events of the redstone engines: (block pos, event, affected state or None). ``actor`` is
    (block pos, entity) while an entity uses a block: the events of that block are its own."""
    for pos, event, state in events:
        post(server, event, _center(pos), actor[1] if actor is not None and pos == actor[0] else None, state)


def post_at_block(server, event: str, pos, entity=None, state: int | None = None) -> None:
    """Level.gameEvent(event, BlockPos, ...): at the centre of the block."""
    post(server, event, _center(pos), entity, state)


def post(server, event: str, point, entity=None, state: int | None = None) -> None:
    """GameEventDispatcher.post. ``entity`` and ``state`` are GameEvent.Context: who caused it and
    the affected block."""
    if getattr(server, "world_storage", None) is None:
        return
    if not _is_valid(event, entity, state):
        _avoided(server, event, point, entity)
        return
    players = _players(server)
    if not players:
        return
    now = game_time(server)
    bx, by, bz = _floor(point)
    for cx in range((bx - MAX_RADIUS) >> 4, ((bx + MAX_RADIUS) >> 4) + 1):
        for cz in range((bz - MAX_RADIUS) >> 4, ((bz + MAX_RADIUS) >> 4) + 1):
            if not _chunk_loaded(players, cx, cz):
                continue
            for pos in _INDEX.positions(server, cx, cz) or ():
                squared = (pos[0] - bx) ** 2 + (pos[1] - by) ** 2 + (pos[2] - bz) ** 2
                if squared <= MAX_RADIUS * MAX_RADIUS:
                    _handle_event(server, pos, squared, event, point, entity, now)


def _avoided(server, event: str, point, entity) -> None:
    """SculkSensorBlockEntity.VibrationUser.canTriggerAvoidVibration: sneaking kept a sensor in reach quiet."""
    if event not in IGNORE_SNEAKING or not getattr(entity, "sneaking", False) or player_of(entity) is not entity \
            or getattr(entity, "gamemode", "") == "spectator" or getattr(entity, "advancement_progress", None) is None:
        return
    from .advancements import is_complete
    if is_complete(entity, "adventure/avoid_vibration"):
        return
    bx, by, bz = _floor(point)
    for cx in range((bx - MAX_RADIUS) >> 4, ((bx + MAX_RADIUS) >> 4) + 1):
        for cz in range((bz - MAX_RADIUS) >> 4, ((bz + MAX_RADIUS) >> 4) + 1):
            if (cx, cz) not in entity.loaded_chunks:
                continue
            for pos in _INDEX.positions(server, cx, cz) or ():
                name = _block(server, pos)[0]
                if name != SHRIEKER and name in RADIUS \
                        and sum((a - b) ** 2 for a, b in zip(pos, (bx, by, bz))) <= RADIUS[name] ** 2:
                    from .advancement_triggers import fire
                    fire(entity, "avoid_vibration", server)
                    return


def _is_valid(event: str, entity, state) -> bool:
    """VibrationSystem.User.isValidVibration, for some kind of listener"""
    if event not in FREQUENCY and event != CLICKING:
        return False
    if entity is not None:
        if getattr(entity, "gamemode", None) == "spectator":
            return False
        if getattr(entity, "sneaking", False) and event in IGNORE_SNEAKING:
            return False
        if getattr(entity, "kind", None) == "item" and any(entity.item_name in names for names in _wool_names()):
            return False                    # ItemEntity.dampensVibrations
    return state is None or state not in _wool_states()[1]


def _handle_event(server, pos, squared: int, event: str, point, entity, now: int) -> None:
    """VibrationSystem.Listener.handleGameEvent"""
    data = _state_of(server).data.get(pos)
    if data is not None and data.current is not None:
        return
    name, props = _block(server, pos)
    radius = RADIUS.get(name)
    if radius is None or squared > radius * radius \
            or not _can_receive(server, pos, name, props, event, _floor(point), entity) \
            or _is_occluded(server, point, pos):
        return
    _schedule(server, pos, event, point, entity, now)


def player_of(entity):
    """SculkShriekerBlockEntity.tryGetPlayer: a player, or the one who threw an item or shot an arrow."""
    if entity is not None and getattr(entity, "kind", None) in ("item", "arrow"):
        entity = getattr(entity, "thrower" if entity.kind == "item" else "owner", None)
    return entity if entity is not None and hasattr(entity, "loaded_chunks") else None


def _can_receive(server, pos, name: str, props: dict, event: str, source_block, entity=None) -> bool:
    """canReceiveVibration of the VibrationUser of SculkSensorBlockEntity,
    CalibratedSculkSensorBlockEntity and SculkShriekerBlockEntity"""
    if name == SHRIEKER:
        return event == CLICKING and props.get("shrieking") != "true" and player_of(entity) is not None
    if event == CLICKING:
        return False
    if name == CALIBRATED:
        # the signal at its back selects one frequency (0: every frequency)
        back = OPPOSITE[props["facing"]]
        dx, dy, dz = DIRECTIONS[back]
        engine = getattr(server, "redstone_engine", None)
        wanted = engine.signal_at(pos[0] + dx, pos[1] + dy, pos[2] + dz, back) if engine is not None else 0
        if wanted != 0 and FREQUENCY[event] != wanted:
            return False
    if source_block == pos and event in ("block_place", "block_destroy"):
        return False
    return props.get("sculk_sensor_phase") == "inactive"


def _schedule(server, pos, event: str, point, entity, now: int) -> None:
    data = _state_of(server).data.setdefault(pos, VibrationData())
    data.add_candidate(Vibration(event, _f32(math.dist(point, _center(pos))), tuple(point), entity), now)


def step_on(server, entity, pos) -> None:
    """SculkSensorBlock.stepOn: walking on a sensor always reaches it, sneaking or not.
    SculkShriekerBlock.stepOn: a player sets it off without any sensor."""
    name, props = _block(server, pos)
    if name == SHRIEKER:
        _shriek(server, pos, player_of(entity))
        return
    if name not in SENSORS or not _can_receive(server, pos, name, props, "step", pos):
        return
    data = _state_of(server).data.get(pos)
    if data is None or data.current is None:
        _schedule(server, pos, "step", (entity.x, entity.y, entity.z), entity, game_time(server))


def _shriek(server, pos, player) -> bool:
    from .sculk_shrieker import try_shriek
    if player is None or not try_shriek(server, pos, player):
        return False
    _state_of(server).shrieks.append(pos)
    return True


# ---------------------------------------------------------------- movement

# BlockTags.CLIMBABLE and powder snow (Entity.isStateClimbable)
_CLIMBABLE = frozenset("minecraft:" + n for n in (
    "ladder", "vine", "scaffolding", "weeping_vines", "weeping_vines_plant", "twisting_vines",
    "twisting_vines_plant", "cave_vines", "cave_vines_plant", "powder_snow"))
TELEPORT_DISTANCE = 10.0            # a longer move in one packet is a teleport, not Entity.move


def _on_pos(server, x: float, y: float, z: float):
    """Entity.getOnPos: the block just under the feet, or with none there the nearest one under
    the player's box (Entity.mainSupportingBlockPos)."""
    from .editing import get_world_block
    by = math.floor(y - 1.0e-5)
    under = (math.floor(x), by, math.floor(z))
    if get_world_block(server, *under):
        return under
    beside = [(bx, by, bz) for bx in range(math.floor(x - 0.3), math.floor(x + 0.3) + 1)
              for bz in range(math.floor(z - 0.3), math.floor(z + 0.3) + 1)
              if get_world_block(server, bx, by, bz)]
    return min(beside, key=lambda p: (p[0] + 0.5 - x) ** 2 + (p[2] + 0.5 - z) ** 2) if beside else under


def player_moved(server, conn) -> None:
    """Entity.move of a player, called with the new position after every movement packet."""
    if getattr(server, "world_storage", None) is None:
        return
    if getattr(conn, "gamemode", "") == "spectator" or getattr(conn, "vehicle", None) is not None:
        conn._vibration_pos, conn._vibration_fall = (conn.x, conn.y, conn.z), 0.0
        return
    flying = bool(getattr(conn, "flying", False))
    # Player.getMovementEmission: nothing while flying or sneaking on the ground
    silent = flying or (getattr(conn, "on_ground", False) and getattr(conn, "sneaking", False))
    if _moved(server, conn, not silent, True, flying) and conn.on_ground:
        step_on(server, conn, _floor((conn.x, conn.y - 0.2, conn.z)))


def entities_moved(server, entities) -> None:
    """Entity.move of everything that is not a player, after the entities' tick."""
    if getattr(server, "world_storage", None) is None or not _players(server):
        return
    now = game_time(server)
    for entity in entities:
        if not entity.alive or entity.kind == "lightning_bolt":
            continue
        # Entity.getMovementEmission: items, orbs and TNT make no steps
        _moved(server, entity, entity.kind in ("mob", "minecart"), False, False)
        # ItemEntity.tick: an item that lies still only moves every 4 ticks
        if entity.on_ground and (entity.kind != "item" or (entity.age_ticks + entity.entity_id) % 4 == 0
                                 or entity.vx ** 2 + entity.vz ** 2 > 1.0e-5):
            under = _floor((entity.x, entity.y - 0.2, entity.z))
            if _INDEX.positions(server, under[0] >> 4, under[2] >> 4):
                step_on(server, entity, under)


def _moved(server, entity, emits: bool, climbs: bool, flying: bool) -> bool:
    """Entity.move and updateInWaterState: splash, hit_ground, step and swim. False when it did not
    move at all. ``emits``: whether its movement makes steps."""
    x, y, z = entity.x, entity.y, entity.z
    last = getattr(entity, "_vibration_pos", None)
    entity._vibration_pos = (x, y, z)
    if last is None or math.dist(last, (x, y, z)) > TELEPORT_DISTANCE:
        entity._vibration_fall = 0.0
        if last is None:
            entity._vibration_wet = _in_water(server, x, y, z)
        return False
    dx, dy, dz = x - last[0], y - last[1], z - last[2]
    on_ground = bool(getattr(entity, "on_ground", False))
    fall = getattr(entity, "_vibration_fall", 0.0)
    landed = on_ground and fall > 0.0
    if not (dx or dy or dz or landed):
        return False

    from .editing import get_world_block
    in_water = _in_water(server, x, y, z)
    if in_water and not getattr(entity, "_vibration_wet", True):
        post(server, "splash", (x, y, z), entity)
    entity._vibration_wet = in_water

    distance = getattr(entity, "_vibration_move", 0.0) + math.sqrt(dx * dx + dz * dz) * 0.6
    on_state, climbing = 0, False
    if climbs or landed or (emits and distance > getattr(entity, "_vibration_next", 1.0)):
        on_pos = _on_pos(server, x, y, z)
        on_state = get_world_block(server, *on_pos) or 0
        climbing = climbs and _block(server, on_pos)[0] in _CLIMBABLE

    # Entity.checkFallDamage: the move that lands does not add to the fall distance
    if landed:
        post(server, "hit_ground", (x, y, z), entity, on_state)
    if on_ground or in_water or climbing or flying:
        entity._vibration_fall = 0.0
    elif dy < 0:
        entity._vibration_fall = fall - dy

    if not emits:
        return True
    if climbing:
        distance = getattr(entity, "_vibration_move", 0.0) + math.sqrt(dx * dx + dy * dy + dz * dz) * 0.6
    entity._vibration_move = distance
    if distance <= getattr(entity, "_vibration_next", 1.0) or on_state == 0:
        return True
    if on_ground or climbing:
        entity._vibration_next = int(distance) + 1        # Entity.nextStep
        post(server, "step", (x, y, z), entity, on_state)
    elif in_water:
        entity._vibration_next = int(distance) + 1
        post(server, "swim", (x, y, z), entity)
    return True


def _in_water(server, x: float, y: float, z: float) -> bool:
    from .editing import get_world_block
    from .random_ticks import _has_fluid
    feet = get_world_block(server, *_floor((x, y, z)))
    return bool(feet) and _has_fluid(feet) and _block(server, _floor((x, y, z)))[0] != "minecraft:lava"


# --------------------------------------------------------------- equipment

_ARMOR_AND_OFFHAND = (36, 37, 38, 39, 40)


def equipment(conn, slots=_ARMOR_AND_OFFHAND) -> dict:
    """Copies of a player's worn items, for post_equipment."""
    inventory = getattr(conn, "inventory_obj", None)
    if inventory is None:
        return {}
    items = {slot: inventory.get_slot(slot) for slot in slots}
    return {slot: None if item is None or item.is_empty else item.copy() for slot, item in items.items()}


def post_equipment(server, conn, before: dict) -> None:
    """LivingEntity.onEquipItem for every slot that now holds a different item."""
    for slot, item in equipment(conn, tuple(before)).items():
        old = before[slot]
        if (item is None and old is None) or (item is not None and old is not None and item.can_stack_with(old)):
            continue
        event = "equip" if item is not None and _is_equipable(item.item_id) else "unequip"
        post(server, event, (conn.x, conn.y, conn.z), conn)


def _is_equipable(item_id: str) -> bool:
    """Equipable.get: armor, elytra, shields, heads and the carved pumpkin"""
    return item_id.endswith(("_helmet", "_chestplate", "_leggings", "_boots", "_armor", "_skull", "_head")) \
        or item_id in ("minecraft:elytra", "minecraft:shield", "minecraft:carved_pumpkin")


# ---------------------------------------------------------------- occlusion


def _is_occluded(server, point, sensor) -> bool:
    """VibrationSystem.Listener.isOccluded: wool on all six slightly shifted rays, from the centre
    of the source block to the centre of the sensor."""
    from .editing import get_world_block
    wool = _wool_states()[0]
    start, end = _center(_floor(point)), _center(sensor)
    seen: dict = {}

    def is_wool(x, y, z) -> bool:
        key = (x, y, z)
        if key not in seen:
            seen[key] = get_world_block(server, x, y, z) in wool
        return seen[key]

    offset = _f32(1.0e-5)
    for dx, dy, dz in DIRECTIONS.values():
        origin = (start[0] + dx * offset, start[1] + dy * offset, start[2] + dz * offset)
        if not any(is_wool(*block) for block in traverse_blocks(origin, end)):
            return False
    return True


def traverse_blocks(start, end):
    """BlockGetter.traverseBlocks: the blocks a ray passes, in order."""
    if start == end:
        return
    to = [e + -1.0e-7 * (s - e) for s, e in zip(start, end)]
    origin = [s + -1.0e-7 * (e - s) for s, e in zip(start, end)]
    block = [math.floor(v) for v in origin]
    yield tuple(block)
    steps, deltas, nexts = [], [], []
    for a, b in zip(origin, to):
        length = b - a
        step = (length > 0) - (length < 0)
        delta = step / length if step else math.inf
        fraction = a - math.floor(a)
        steps.append(step)
        deltas.append(delta)
        nexts.append(delta * (1.0 - fraction if step > 0 else fraction) if step else math.inf)
    while min(nexts) <= 1.0:
        if nexts[0] < nexts[1]:
            axis = 0 if nexts[0] < nexts[2] else 2
        else:
            axis = 1 if nexts[1] < nexts[2] else 2
        block[axis] += steps[axis]
        nexts[axis] += deltas[axis]
        yield tuple(block)


# ------------------------------------------------------------------ ticking


def tick_sensors(server) -> bool:
    """VibrationSystem.Ticker.tick of every listener with a vibration. True if one was activated."""
    state = server.__dict__.get("_vibrations")
    if state is None or not state.data:
        return False
    players = _players(server)
    now = game_time(server)
    activated = False
    for pos, data in list(state.data.items()):
        cx, cz = pos[0] >> 4, pos[2] >> 4
        if not _chunk_loaded(players, cx, cz):
            continue                                # an unloaded block entity does not tick
        name, _ = _block(server, pos)
        if name not in RADIUS:
            del state.data[pos]
            continue
        if data.current is None and data.candidate is not None and data.candidate_time < now:
            data.current, data.candidate = data.candidate, None
            data.delay = math.floor(data.current.distance)
            state.particles.append((data.current.source, pos, data.delay))
        if data.current is not None:
            data.delay = max(0, data.delay - 1)
            # requiresAdjacentChunksToBeTicking: wait at the sensor until the chunks around it are loaded
            if data.delay <= 0 and all(_chunk_loaded(players, cx + dx, cz + dz)
                                       for dx in (-1, 0, 1) for dz in (-1, 0, 1)):
                vibration, data.current = data.current, None
                activated |= _receive(server, pos, name, vibration)
        if data.current is None and data.candidate is None:
            state.data.pop(pos, None)
    return activated


def _receive(server, pos, name: str, vibration: Vibration) -> bool:
    """VibrationUser.onReceiveVibration; for a sensor then SculkSensorBlock.tryResonateVibration"""
    if name == SHRIEKER:
        return _shriek(server, pos, player_of(vibration.entity))
    engine = getattr(server, "redstone_engine", None)
    if engine is None:
        return False
    frequency = FREQUENCY[vibration.event]
    distance = _f32(math.dist(_floor(vibration.source), pos))
    if not engine.on_sculk_activate(*pos, redstone_strength(distance, RADIUS[name]), frequency):
        return False
    for dx, dy, dz in DIRECTIONS.values():
        beside = (pos[0] + dx, pos[1] + dy, pos[2] + dz)
        if _block(server, beside)[0] == "minecraft:amethyst_block":     # #minecraft:vibration_resonators
            post_at_block(server, f"resonate_{frequency}", beside, vibration.entity)
            _state_of(server).sounds.append((beside, "minecraft:block.amethyst_block.resonate",
                                             2.0 ** ((RESONANCE_NOTES[frequency] - 12) / 12.0)))
    post_at_block(server, CLICKING, pos, vibration.entity)
    return True


async def tick(server) -> None:
    """Every game tick, with the other block entities."""
    activated = tick_sensors(server)
    state = server.__dict__.get("_vibrations")
    if state is None:
        return
    particles, state.particles = state.particles, []
    sounds, state.sounds = state.sounds, []
    for source, pos, ticks in particles:
        await _send_particle(server, source, pos, ticks)
    if activated:
        await server.flush_redstone_output()
    for pos, sound, pitch in sounds:
        await server.play_sound(pos, sound, 1.0, pitch)
    shrieks, state.shrieks = state.shrieks, []
    if shrieks:
        from handlers.play.blocks import _broadcast_world_event
        from .sculk_shrieker import LEVEL_EVENT_SHRIEK
        for pos in shrieks:
            await _broadcast_world_event(server, LEVEL_EVENT_SHRIEK, *pos)


def particle_payload(source, pos, ticks: int) -> bytes:
    """Level Particles with a VibrationParticleOption that flies to the block ``pos``."""
    from protocol.data_types import write_boolean, write_double, write_float, write_int, write_position, write_varint
    return (write_boolean(False) + b"".join(write_double(v) for v in source)
            + write_float(0.0) * 3 + write_float(0.0) + write_int(1)
            + write_varint(VIBRATION_PARTICLE)
            + write_varint(0) + write_position(*pos)        # position source type minecraft:block
            + write_varint(ticks))


async def _send_particle(server, source, pos, ticks: int) -> None:
    from protocol.packet_map import get_clientbound_packet
    payload = particle_payload(source, pos, ticks)
    for player in _players(server):
        if player.protocol_version != 767 or math.dist((player.x, player.y, player.z), source) >= PARTICLE_RANGE:
            continue
        pid = get_clientbound_packet(player.protocol_version, "particle")
        if pid is not None:
            await player.send_packet(pid, payload)
