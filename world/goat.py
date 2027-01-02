"""Goats: they ram who stands still in front of them, lose their horns on rocks and jump over gaps (vanilla 1.21.1 Goat,
GoatAi, PrepareRamNearestTarget, RamTarget, LongJumpToRandomPos, LongJumpMidJump)."""

from __future__ import annotations

import math
import random

from .mob_physics import JUMP, collisions, width_of

SCREAMING_CHANCE, ONE_HORN_CHANCE = 0.02, 0.1
REGULAR_HORNS = ("ponder", "sing", "seek", "feel")
HORNS = REGULAR_HORNS + ("admire", "call", "yearn", "dream")            # the order of the instrument registry
EVENT_LOWER_HEAD, EVENT_RAISE_HEAD = 58, 59
LEAP_WAIT, RAM_WAIT, SCREAMER_RAM_WAIT = (600, 1200), (600, 6000), (100, 300)
SIGHT = 16.0
RAM_MIN, RAM_MAX = 4, 7                                                 # blocks to the target
PREPARE_TICKS, AIM_TICKS, RAM_TICKS = 160, 20, 200
LEAP_REACH, LEAP_TRIES, LEAP_AIM_TICKS, FLIGHT_TICKS = 5, 20, 40, 100
PLACES_PER_TICK = 1 + 11 ** 3 // LEAP_TRIES                             # vanilla looks at all of them at once
MAX_SPEED = 0.42 * 3.5714288
ANGLES = (65, 70, 75, 80)
WALK, RUN = 1.25 ** 2, 3.0 ** 2                     # a speed modifier counts twice: world/horse.py
GRAVITY = 0.08
_SIDES = ((0, -1), (1, 0), (0, 1), (-1, 0))
_rng = random.Random()


class Ram:
    __slots__ = ("target", "at", "spots", "ready", "since", "aiming", "edge", "way")

    def __init__(self, target, since: int):
        self.target, self.since = target, since
        self.at, self.spots, self.ready = None, [], False               # where the target stands, where to start from
        self.aiming = None                          # since when it stands there with its head down
        self.edge = self.way = None                 # where it runs to, and the direction


class Leap:
    __slots__ = ("start", "places", "tries", "speed", "since", "near")

    def __init__(self, mob):
        self.start = mob.x, mob.y, mob.z
        x, y, z = _block(mob)
        reach = range(-LEAP_REACH, LEAP_REACH + 1)
        # a weighted choice without putting back: the weight is the squared distance
        self.places = sorted((_rng.random() ** (1.0 / (dx * dx + dy * dy + dz * dz)), (x + dx, y + dy, z + dz))
                             for dx in reach for dy in reach for dz in reach if dx or dy or dz)
        self.tries, self.speed, self.since, self.near = LEAP_TRIES, None, 0, None


class Goat:
    """What only goats have: MobEntity.goat"""
    __slots__ = ("screaming", "left_horn", "right_horn", "ram_wait", "leap_wait", "ram", "leap", "flying")

    def __init__(self):
        self.screaming, self.left_horn, self.right_horn = False, True, True
        self.ram_wait = self.leap_wait = 0
        self.ram = self.leap = None
        self.flying = 0                             # the ticks in the air + 1


def _block(entity) -> tuple[int, int, int]:
    return math.floor(entity.x), math.floor(entity.y), math.floor(entity.z)


def sound(mob, name: str) -> str:
    return f"entity.goat.{'screaming.' if mob.goat.screaming else ''}{name}"


# ---------------------------------------------------------------- birth, age, horns

def finalize_spawn(mob, rng) -> None:
    """Before the age is known, like Goat.finalizeSpawn: a baby loses the horns again"""
    _rest(mob, rng)
    mob.goat.screaming = rng.random() < SCREAMING_CHANCE
    grew(mob)
    if mob.age >= 0 and rng.random() < ONE_HORN_CHANCE:
        setattr(mob.goat, rng.choice(("left_horn", "right_horn")), False)


def _rest(mob, rng) -> None:
    mob.goat.leap_wait, mob.goat.ram_wait = rng.randint(*LEAP_WAIT), rng.randint(*RAM_WAIT)


def grew(mob) -> None:
    """ageBoundaryReached"""
    mob.goat.left_horn = mob.goat.right_horn = mob.age >= 0
    mob.attributes.set_base("generic.attack_damage", 2.0 if mob.age >= 0 else 1.0)


def inherit(child, mob, partner) -> None:
    _rest(child, _rng)
    child.goat.screaming = _rng.choice((mob, partner)).goat.screaming or _rng.random() < SCREAMING_CHANCE


def horn_of(mob):
    """Goat.createHorn: the UUID decides which one, with java.util.Random.nextInt(4)"""
    from .inventory import ItemStack
    mixed = mob.uuid_value.int >> 64 ^ mob.uuid_value.int & (1 << 64) - 1
    seed = (mixed >> 32 ^ mixed) & 0xFFFFFFFF
    seed -= (seed >> 31) << 32
    first = ((seed ^ 0x5DEECE66D) * 0x5DEECE66D + 0xB) & (1 << 48) - 1
    name = HORNS[(first >> 46) + (len(REGULAR_HORNS) if mob.goat.screaming else 0)]
    return ItemStack("minecraft:goat_horn", 1, nbt={"instrument": f"minecraft:{name}_goat_horn"})


def drop_horn(mob, server) -> bool:
    from .animals import _announce
    horns = [name for name in ("left_horn", "right_horn") if getattr(mob.goat, name)]
    if not horns:
        return False
    setattr(mob.goat, _rng.choice(horns), False)
    horn = horn_of(mob)
    item = server.entity_manager.create_item(mob.x, mob.y, mob.z, horn.item_id, 1, stack=horn)
    item.pickup_delay = 0
    item.vx, item.vy, item.vz = _rng.uniform(-0.2, 0.2), _rng.uniform(0.3, 0.7), _rng.uniform(-0.2, 0.2)
    _announce(server, item)
    return True


# ---------------------------------------------------------------- ramming

def _may_ram(target, server) -> bool:
    """RAM_TARGET_CONDITIONS"""
    from .enderman import _attackable
    if hasattr(target, "inventory_obj"):
        peaceful = str(server.config.get("difficulty", "normal")).lower() == "peaceful"
        return not peaceful and _attackable(target) and target in server.get_online_players()
    return (target.alive and target.health > 0 and target.mob_type != "goat" and not target.invulnerable
            and server.entity_manager.get_entity(target.entity_id) is target)


def _find_target(mob, server):
    from .fleeing import mobs_by_type, nearest_seen
    others = [other for kind, mobs in mobs_by_type(server).items() if kind != "goat" for other in mobs]
    return nearest_seen(mob, [other for other in (*server.get_online_players(), *others) if _may_ram(other, server)],
                        SIGHT, server, SIGHT)


def _solid(server, x: int, y: int, z: int) -> bool:
    """BlockState.isSolidRender"""
    from .lighting import _light_tables
    state = server.get_block_at(x, y, z)
    return bool(state) and _light_tables()[0][state] == 15


def _free_ground(search, server, x: int, y: int, z: int) -> bool:
    return _solid(server, x, y - 1, z) and search.costs[search.type(x, y, z)] == 0


def _starts(mob, server, at: tuple) -> list:
    """calculateRamStartPosition: where it could begin to run, the nearest first"""
    from .pathfinding import _Search, view_of
    search, (x, y, z), found = _Search(view_of(server), mob), at, []
    if not _free_ground(search, server, x, y, z):
        return found
    for dx, dz in _SIDES:
        far = 0
        while far < RAM_MAX and _free_ground(search, server, x + dx * (far + 1), y, z + dz * (far + 1)):
            far += 1
        if far >= RAM_MIN:
            found.append((x + dx * far, y, z + dz * far))
    return sorted(found, key=lambda spot: math.dist(spot, _block(mob)))


def _prepare(mob, server) -> None:
    """PrepareRamNearestTarget.tick"""
    from . import pathfinding as pf
    from .animals import _queue
    goat, ram = mob.goat, mob.goat.ram
    if mob.age_ticks - ram.since > PREPARE_TICKS or not _may_ram(ram.target, server):
        return _stop_ram(mob, server, failed=True)
    if _block(ram.target) != ram.at:                # it moved: from the beginning
        if ram.aiming is not None:
            _queue(server, ("status", mob, EVENT_RAISE_HEAD))
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
        ram.at, ram.ready, ram.aiming = _block(ram.target), False, None
        ram.spots = _starts(mob, server, ram.at)
    if not ram.ready and ram.spots:
        x, y, z = ram.spots[0]
        found = pf.plan(mob, server, x + 0.5, y, z + 0.5)
        if found is None:
            return None
        ram.ready = found
        if not found:
            ram.spots.pop(0)
            mob.nav.stop()
    if not ram.spots:
        return _stop_ram(mob, server, failed=True)
    if not ram.ready:
        return None
    spot, target = ram.spots[0], ram.target
    if pf.follow(mob, float(mob.profile["speed"]) * WALK):
        return None
    if _block(mob) != spot:
        ram.ready = False                           # got stuck: once more
        return None
    mob._look_at(target.x, target.y, target.z)
    if ram.aiming is None:
        ram.aiming = mob.age_ticks
        _queue(server, ("status", mob, EVENT_LOWER_HEAD))
    if mob.age_ticks - ram.aiming < AIM_TICKS:
        return None
    # RamTarget.start: to the far side of the block where the target stands
    x, y, z = ram.at
    ram.edge = tuple(v + 0.5 + 0.5 * ((v > own) - (v < own)) for v, own in ((x, spot[0]), (z, spot[2])))
    dx, dz = ram.edge[0] - spot[0], ram.edge[1] - spot[2]
    length = math.hypot(dx, dz)
    ram.way, ram.since, ram.ready = (dx / length, dz / length), mob.age_ticks, False
    mob.nav.stop()
    _queue(server, ("sound", mob, sound(mob, "prepare_ram"), 1.0, _pitch(mob)))
    return None


def _pitch(mob) -> float:
    return (_rng.random() - _rng.random()) * 0.2 + (1.5 if mob.age < 0 else 1.0)


def _touched(mob, server):
    """The first one in its way"""
    half, height = width_of(mob) / 2, float(mob.profile["height"])
    for other in (*server.get_online_players(), *server.entity_manager.of_kind("mob")):
        player = hasattr(other, "inventory_obj")
        reach = half + (0.6 if player else width_of(other)) / 2
        if (abs(other.x - mob.x) < reach and abs(other.z - mob.z) < reach and other.y < mob.y + height
                and mob.y < other.y + (1.8 if player else float(other.profile.get("height", 1.8)))
                and _may_ram(other, server)):
            return other
    return None


def _ram(mob, server) -> None:
    """RamTarget.tick"""
    from . import pathfinding as pf
    from .animals import _queue
    from .random_ticks import _name_props, block_tag
    ram = mob.goat.ram
    target = _touched(mob, server)
    if target is not None:
        _queue(server, ("ram", mob, target, ram.way))
        _queue(server, ("sound", mob, sound(mob, "ram_impact")))
        return _stop_ram(mob, server)
    length = math.hypot(mob.vx, mob.vz)
    dx, dz = (mob.vx / length, mob.vz / length) if length > 1.0e-4 else (0.0, 0.0)
    x, y, z = math.floor(mob.x + dx), math.floor(mob.y), math.floor(mob.z + dz)
    rocks = block_tag("minecraft:snaps_goat_horn")
    if any(_name_props(server.get_block_at(x, y + up, z))[0] in rocks for up in (0, 1)):
        _queue(server, ("sound", mob, sound(mob, "ram_impact")))
        if drop_horn(mob, server):
            _queue(server, ("sound", mob, sound(mob, "horn_break")))
        return _stop_ram(mob, server)
    if mob.age_ticks - ram.since > RAM_TICKS:
        return _stop_ram(mob, server)
    if not ram.ready:
        x, z = (math.floor(v) for v in ram.edge)
        if pf.plan(mob, server, x + 0.5, ram.at[1], z + 0.5) is None:
            return None
        ram.ready = True
    if not pf.follow(mob, float(mob.profile["speed"]) * RUN):
        return _stop_ram(mob, server)
    return None


def _stop_ram(mob, server, failed: bool = False) -> None:
    from .animals import _queue
    goat = mob.goat
    wait = SCREAMER_RAM_WAIT if goat.screaming else RAM_WAIT
    if goat.ram.aiming is not None:
        _queue(server, ("status", mob, EVENT_RAISE_HEAD))
    goat.ram, goat.ram_wait = None, wait[0] if failed else _rng.randint(*wait)
    mob.nav.stop()


async def strike(mob, enemy, way: tuple, server) -> None:
    """The hit: it makes nobody angry, and throws the target far away"""
    from .arrows import knocked, send_motion
    hurt = False
    damage = mob.attributes.value("generic.attack_damage")
    kind = "minecraft:mob_attack_no_aggro"
    if hasattr(enemy, "inventory_obj"):
        from handlers.play.join import _damage_player
        before = enemy.health + getattr(enemy, "absorption", 0.0)
        await _damage_player(enemy, damage, "goat", server)
        hurt = enemy.health + getattr(enemy, "absorption", 0.0) < before
        if hurt and enemy.health <= 0:
            from .advancement_triggers import fire
            fire(enemy, "entity_killed_player", server, entity=mob)
    else:
        from handlers.play.combat import _broadcast_entity_hurt, damage_mob
        before = enemy.health + enemy.absorption
        killed = damage_mob(server, enemy, damage, source=mob, damage_type=kind)
        hurt = killed or enemy.health + enemy.absorption < before
        if hurt:
            await _broadcast_entity_hurt(server, enemy.entity_id, enemy.x, enemy.z, attacker=mob, damage_type=kind,
                                         dead=killed)
    if enemy.health <= 0:
        return
    effects, more = getattr(mob, "effects", None), 0
    if effects is not None:
        fast, slow = effects.get("speed"), effects.get("slowness")
        more = (fast.amplifier + 1 if fast else 0) - (slow.amplifier + 1 if slow else 0)
    speed = mob.attributes.value("generic.movement_speed") * 3.0
    force = (max(0.2, min(3.0, speed * 1.65)) + 0.25 * more) * (1.0 if mob.age < 0 else 2.5)
    await send_motion(server, enemy, knocked(enemy, *way, force, knocked(enemy, *way, 0.4) if hurt else None))


# ---------------------------------------------------------------- long jumps

def jump_speed(mob, server, place: tuple) -> tuple | None:
    """LongJumpUtil.calculateJumpVectorForAngle with the angles in a random order: the velocity that takes it there"""
    dx, dz = place[0] + 0.5 - mob.x, place[2] + 0.5 - mob.z
    flat = math.hypot(dx, dz)
    if flat < 1.0e-4:
        return None
    east, south = dx / flat, dz / flat
    far, high = abs(flat - 0.5), place[1] + 0.5 - mob.y                 # half a block short of the middle
    if flat < 0.5:
        east, south = -east, -south
    limit = mob.attributes.value("generic.jump_strength") / 0.42 * MAX_SPEED
    for angle in _rng.sample(ANGLES, len(ANGLES)):
        sin, cos = math.sin(math.radians(angle)), math.cos(math.radians(angle))
        below = far * 2.0 * sin * cos - 2.0 * high * cos * cos
        squared = far * far * GRAVITY / below if below else -1.0
        if squared < 0.0 or math.sqrt(squared) > limit:
            continue
        speed = math.sqrt(squared)
        if speed * cos > 1.0e-9 and _clear(mob, server, far, sin / cos, squared * cos * cos, speed * cos, east, south):
            return speed * cos * 0.95 * east, speed * sin * 0.95, speed * cos * 0.95 * south
    return None


def _clear(mob, server, far, slope, flat_squared, flat_speed, east, south) -> bool:
    """Nothing in the way of the curve, for the smaller box of a goat in the air"""
    width, height = flying_size(mob)
    half, step = width / 2, min(width, height)
    parts = math.ceil(far / flat_speed) * 2
    last = None
    for k in range(1, parts):
        gone = far * k / parts
        point = mob.x + gone * east, mob.y + slope * gone - gone * gone * GRAVITY / (2.0 * flat_squared), mob.z + gone * south
        if last is not None:
            length = math.dist(last, point)
            steps = math.ceil(length / step)
            for n in range(1, steps + 1):
                part = 1.0 if n == steps else n * step * 0.9 / length
                x, y, z = (a + (b - a) * part for a, b in zip(last, point))
                if collisions(server, x - half, y, z - half, x + half, y + height, z + half):
                    return False
        last = point
    return True


def flying_size(mob) -> tuple[float, float]:
    """LONG_JUMPING_DIMENSIONS: (width, height)"""
    scale = 0.7 * (0.5 if mob.age < 0 else 1.0)
    return 0.9 * scale, 1.3 * scale


def _start_leap(mob, server) -> None:
    from .mob_physics import in_water
    from .pathfinding import LAVA, STICKY_HONEY, view_of
    x, y, z = _block(mob)
    if not mob.on_ground or in_water(mob, server) or view_of(server).raw(x, y, z) in (LAVA, STICKY_HONEY):
        mob.goat.leap_wait = _rng.randint(*LEAP_WAIT) // 2
        return
    mob.nav.stop()
    mob.vx = mob.vz = 0.0
    mob.goat.leap = Leap(mob)


def _leap(mob, server) -> bool:
    """LongJumpToRandomPos.tick: looks for a place that it cannot walk to, aims for two seconds and jumps"""
    from .animals import _queue
    from .pathfinding import _Search, reachable, view_of
    goat, leap = mob.goat, mob.goat.leap
    if ((mob.x, mob.y, mob.z) != leap.start or leap.tries <= 0 or mob.in_water
            or (leap.speed is None and not leap.places)):
        goat.leap, goat.leap_wait = None, _rng.randint(*LEAP_WAIT) // 2
        mob.nav.stop()
        return False
    mob.vx = mob.vz = 0.0
    if leap.speed is not None:
        if mob.age_ticks - leap.since < LEAP_AIM_TICKS:
            return True
        mob.vx, mob.vy, mob.vz = leap.speed
        mob.vy += JUMP - 0.42                       # mob_physics.move takes the gravity off first
        goat.leap, goat.flying = None, 1
        mob.on_ground, mob.support, mob.airborne = False, None, True
        mob.refresh_profile()
        _queue(server, ("sound", mob, sound(mob, "long_jump")))
        return True
    if leap.near is None:
        leap.near = reachable(mob, server, 8.0)
        if leap.near is None:
            return True
    leap.tries -= 1
    search, (x, _, z) = _Search(view_of(server), mob), _block(mob)
    for _ in range(min(PLACES_PER_TICK, len(leap.places))):
        place = leap.places.pop()[1]
        if ((place[0], place[2]) == (x, z) or place in leap.near or not _free_ground(search, server, *place)):
            continue
        leap.speed = jump_speed(mob, server, place)
        if leap.speed is not None:
            leap.since = mob.age_ticks
            mob._look_at(place[0] + 0.5, place[1], place[2] + 0.5)
            break
    return True


def _fly(mob, server) -> bool:
    """LongJumpMidJump"""
    from .animals import _queue
    goat = mob.goat
    goat.flying += 1
    if not (mob.on_ground or mob.in_water) and goat.flying <= FLIGHT_TICKS:
        return True
    if mob.on_ground:
        mob.vx, mob.vz = mob.vx * 0.1, mob.vz * 0.1
        _queue(server, ("sound", mob, "entity.goat.step", 2.0, 1.0))
    goat.flying, goat.leap_wait, mob.airborne = 0, _rng.randint(*LEAP_WAIT), False
    small = width_of(mob)
    mob.refresh_profile()
    _make_room(mob, server, (width_of(mob) - small) / 2)
    return False


def _make_room(mob, server, more: float) -> None:
    """Entity.fudgePositionAfterSizeChange: away from the wall next to which it landed"""
    from .mob_physics import is_free
    shifts = sorted(((dx, dz) for dx in (0.0, -more, more) for dz in (0.0, -more, more)), key=lambda way: math.hypot(*way))
    for dx, dz in shifts:
        if is_free(server, mob, mob.x + dx, mob.y, mob.z + dz, 1.0e-6):
            mob.x, mob.z = mob.x + dx, mob.z + dz
            return


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    from . import animals
    goat = mob.goat
    goat.ram_wait, goat.leap_wait = max(0, goat.ram_wait - 1), max(0, goat.leap_wait - 1)
    if goat.flying and _fly(mob, server):
        return True
    if mob.panic_ticks or mob.panic_to:
        if goat.ram is not None:
            _stop_ram(mob, server, failed=goat.ram.edge is None)
        goat.leap = None
    if _decide(mob, server, goat, animals):
        mob.target_x = mob.target_y = mob.target_z = None
        mob.look_time = 0
        return True
    mob._tick_passive_ai(server)
    return True


def _decide(mob, server, goat, animals) -> bool:
    if goat.ram is not None:
        (_ram if goat.ram.edge is not None else _prepare)(mob, server)
        return True
    if goat.leap is not None and _leap(mob, server):
        return True
    if (((mob.panic_ticks or mob.panic_to) and animals._panic(mob, server))
            or (mob.in_love > 0 and animals._breed(mob, server)) or animals._tempt(mob, server)):
        return True
    if goat.ram_wait == 0:
        target = _find_target(mob, server)
        if target is not None:
            mob.nav.stop()
            goat.ram = Ram(target, mob.age_ticks)
            _prepare(mob, server)
            return True
        goat.ram_wait = (SCREAMER_RAM_WAIT if goat.screaming else RAM_WAIT)[0]
    if goat.leap_wait == 0 and mob.target_x is None and mob.parent is None:
        _start_leap(mob, server)
        return goat.leap is not None
    return mob.age < 0 and animals._follow_parent(mob, server)


# ---------------------------------------------------------------- data

def own_data(mob) -> tuple:
    goat = mob.goat
    return ((6, "pose", 6 if goat.flying else 0), (17, "bool", goat.screaming), (18, "bool", goat.left_horn),
            (19, "bool", goat.right_horn))


_MEMORIES = {"minecraft:long_jump_cooling_down": "leap_wait", "minecraft:ram_cooldown_ticks": "ram_wait"}


def save(mob, tag: dict) -> None:
    from protocol.nbt import NbtByte
    goat = mob.goat
    tag.update(IsScreamingGoat=NbtByte(goat.screaming), HasLeftHorn=NbtByte(goat.left_horn),
               HasRightHorn=NbtByte(goat.right_horn),
               Brain={"memories": {key: {"value": getattr(goat, name)} for key, name in _MEMORIES.items()
                                   if getattr(goat, name) > 0}})


def load(mob, tag: dict) -> None:
    from .snbt import is_number, number
    goat = mob.goat
    goat.screaming, goat.left_horn, goat.right_horn = (
        bool(number(tag.get(key))) for key in ("IsScreamingGoat", "HasLeftHorn", "HasRightHorn"))
    brain = tag.get("Brain")
    memories = brain.get("memories") if isinstance(brain, dict) else None
    for key, name in _MEMORIES.items():
        entry = memories.get(key) if isinstance(memories, dict) else None
        value = entry.get("value") if isinstance(entry, dict) else None
        setattr(goat, name, max(0, int(number(value))) if is_number(value) else 0)
