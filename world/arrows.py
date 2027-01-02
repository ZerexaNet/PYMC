"""Arrows (AbstractArrow, Arrow and SpectralArrow, 1.21.1): flight, hits, pick-up and what they do to blocks.

``ArrowEntity.tick`` moves the arrow in the synchronous entity tick. A hit is put into ``EntityManager.mob_events``
and carried out by ``run_event`` in the same game tick. Arrows are not saved with the world.
"""

from __future__ import annotations

import math
import random

from .entities import Entity

DISALLOWED, ALLOWED, CREATIVE_ONLY = range(3)       # AbstractArrow.Pickup
HALF_WIDTH, HEIGHT = 0.25, 0.5
GRAVITY, LIFETIME = 0.05, 1200
FLAME_TICKS = 2000                                  # the enchantment Flame: 100 seconds
ARROWS = frozenset({"minecraft:arrow", "minecraft:tipped_arrow", "minecraft:spectral_arrow"})
SOUND_NEUTRAL = 6
_rng = random.Random()


def is_arrow(item_id: str) -> bool:
    return item_id in ARROWS


def triangle(rng, middle: float, spread: float) -> float:
    """RandomSource.triangle"""
    return middle + spread * (rng.random() - rng.random())


def bow_power(ticks: int) -> float:
    """BowItem.getPowerForTime"""
    f = ticks / 20.0
    return min(1.0, (f * f + f * 2.0) / 3.0)


def box_of(entity) -> tuple:
    """The bounding box as (x0, y0, z0, x1, y1, z1)"""
    if hasattr(entity, "inventory_obj"):
        half, height = 0.3, 1.5 if getattr(entity, "sneaking", False) else 1.8
    elif entity.kind == "minecart":
        half, height = 0.49, 0.7
    elif entity.kind == "arrow":
        half, height = HALF_WIDTH, HEIGHT
    elif entity.kind == "llama_spit":
        half = height = entity.profile["height"]
        half /= 2
    else:
        from .mob_physics import width_of
        half, height = width_of(entity) / 2, float(entity.profile.get("height", 1.8))
    return entity.x - half, entity.y, entity.z - half, entity.x + half, entity.y + height, entity.z + half


def _overlap(a, b) -> bool:
    return all(a[i] < b[i + 3] and b[i] < a[i + 3] for i in range(3))


def _grow(box, by: float) -> tuple:
    return tuple(v - by for v in box[:3]) + tuple(v + by for v in box[3:])


class ArrowEntity(Entity):
    damage_type, reason_suffix = "minecraft:arrow", "的箭"

    def __init__(self, entity_id: int, x: float, y: float, z: float, stack=None, weapon=None, owner=None):
        super().__init__(entity_id=entity_id, kind="arrow", x=x, y=y, z=z)
        from .effects import potion_effects
        from .inventory import ItemStack
        self.item = stack or ItemStack("minecraft:arrow", 1)
        self.weapon, self.owner = weapon, owner
        self.variant = "spectral_arrow" if self.item.item_id == "minecraft:spectral_arrow" else "arrow"
        self.metadata = {"mob_type": self.variant}
        self.profile = {"height": HEIGHT}           # monsters.is_wet
        potion = self.item.nbt.get("potion") if self.item.item_id == "minecraft:tipped_arrow" else None
        self.potion = str(potion) if potion else None
        self.effects = potion_effects(self.potion, 0.125) if self.potion else []
        self.base_damage = 2.0
        self.critical = self.in_ground = self.shot = self.left_owner = False
        self.pickup = ALLOWED if hasattr(owner, "inventory_obj") else DISALLOWED
        self.shake = self.life = 0
        self.fire_ticks = 0
        self.block_state: int | None = None         # what it is stuck in

    @property
    def spawn_data(self) -> int:
        """The data of Add Entity: who shot it"""
        return getattr(self.owner, "entity_id", 0)

    def shoot(self, dx: float, dy: float, dz: float, power: float, inaccuracy: float) -> None:
        """Projectile.shoot"""
        length = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        spread = 0.0172275 * inaccuracy
        self.vx, self.vy, self.vz = ((v / length + triangle(_rng, 0.0, spread)) * power for v in (dx, dy, dz))
        self._turn()

    def _turn(self) -> None:
        self.yaw = math.degrees(math.atan2(self.vx, self.vz))
        self.pitch = math.degrees(math.atan2(self.vy, math.hypot(self.vx, self.vz)))

    def begin_tick(self, server) -> bool:
        """Projectile.tick. False when it is gone."""
        Entity.tick(self, server)
        from .vibrations import post
        storage = getattr(server, "entity_storage", None)
        if self.y < -128 or (storage is not None
                             and (math.floor(self.x) >> 4, math.floor(self.z) >> 4) not in storage.active):
            self.alive = False
            return False
        if not self.shot:
            self.shot = True
            post(server, "projectile_shoot", (self.x, self.y, self.z), self.owner)
        if not self.left_owner:
            self.left_owner = self._has_left_owner()
        return True

    def tick(self, server) -> None:
        if not self.begin_tick(server):
            return
        from .block_shapes import collision_boxes, raycast
        from .vibrations import _in_water
        events = server.entity_manager.mob_events
        at = math.floor(self.x), math.floor(self.y), math.floor(self.z)
        state = server.get_block_at(*at) or 0
        if any(b[0] <= self.x - at[0] < b[3] and b[1] <= self.y - at[1] < b[4] and b[2] <= self.z - at[2] < b[5]
               for b in collision_boxes(state)):
            self.in_ground = True
        self.shake = max(0, self.shake - 1)
        if self.fire_ticks > 0:
            from .monsters import is_wet
            self.fire_ticks = 0 if is_wet(self, server) else self.fire_ticks - 1
        if self.in_ground:
            if self.block_state != state and not self._touches_block(server):
                self.in_ground, self.life = False, 0        # startFalling
                self.vx, self.vy, self.vz = (v * _rng.random() * 0.2 for v in (self.vx, self.vy, self.vz))
                events.append(("arrow_moved", self))
                return
            self.life += 1
            if self.life >= LIFETIME:
                self.alive = False
            return

        self.life = 0
        start = self.x, self.y, self.z
        end = self.x + self.vx, self.y + self.vy, self.z + self.vz
        hit = raycast(server.get_block_at, start, end)
        target = self._find_target(server, start, end if hit is None else hit[2])
        if target is not None:
            events.append(("arrow_hit", self, target))      # it goes on from there
            return
        if hit is not None:
            self._land(server, hit)
            events.append(("arrow_block", self, *hit))
        else:
            self.x, self.y, self.z = end
        self._slow_down(_in_water(server, *start))
        self._touch_blocks(server)

    def _slow_down(self, wet: bool) -> None:
        if not self.in_ground:
            self._turn()
        drag = 0.6 if wet else 0.99
        self.vx, self.vy, self.vz = self.vx * drag, self.vy * drag - GRAVITY, self.vz * drag

    def go_on(self) -> None:
        """The rest of the tick after it hit an entity and was not used up."""
        self.x, self.y, self.z = self.x + self.vx, self.y + self.vy, self.z + self.vz
        self._slow_down(False)

    def _touches_block(self, server) -> bool:
        from .block_shapes import collision_boxes
        box = self.x - 0.06, self.y - 0.06, self.z - 0.06, self.x + 0.06, self.y + 0.06, self.z + 0.06
        for pos in _blocks_of(box):
            for shape in collision_boxes(server.get_block_at(*pos)):
                if _overlap(box, tuple(pos[i % 3] + v for i, v in enumerate(shape))):
                    return True
        return False

    def _has_left_owner(self) -> bool:
        owner = self.owner
        if owner is None:
            return True
        box, way = box_of(self), (self.vx, self.vy, self.vz)
        swept = tuple(box[i] + min(0.0, way[i]) - 1.0 for i in range(3)) + tuple(
            box[i + 3] + max(0.0, way[i]) + 1.0 for i in range(3))
        return not _overlap(swept, box_of(owner))

    def _find_target(self, server, start, end):
        """ProjectileUtil.getEntityHitResult: the nearest entity whose box, 0.3 larger, the way crosses"""
        from .block_shapes import clip_box
        nearest = None
        for entity in _targets(server):
            if not self.left_owner and (entity is self.owner or entity is getattr(self.owner, "vehicle", None)):
                continue
            if abs(entity.x - self.x) > 12.0 or abs(entity.z - self.z) > 12.0:
                continue
            hit = clip_box(_grow(box_of(entity), 0.3), start, end)
            if hit is None or (nearest is not None and hit[0] >= nearest[0]):
                continue
            if (hasattr(entity, "inventory_obj") and hasattr(self.owner, "inventory_obj")
                    and entity is not self.owner and not server.config.get("pvp", True)):
                continue
            nearest = hit[0], entity
        return None if nearest is None else nearest[1]

    def _land(self, server, hit) -> None:
        """AbstractArrow.onHitBlock: 0.05 blocks before the surface"""
        pos, _, point = hit
        self.block_state = server.get_block_at(*pos) or 0
        way = point[0] - self.x, point[1] - self.y, point[2] - self.z
        length = math.sqrt(sum(v * v for v in way))
        self._turn()
        self.vx, self.vy, self.vz = way
        back = 0.05 / length if length > 1.0e-5 else 0.0
        self.x, self.y, self.z = (p - v * back for p, v in zip(point, way))
        self.in_ground, self.shake, self.critical = True, 7, False

    def _touch_blocks(self, server) -> None:
        """Entity.checkInsideBlocks for what an arrow sets off"""
        engine = getattr(server, "redstone_engine", None)
        if engine is None:
            return
        sensitive = _sensitive_states()
        for pos in _blocks_of(_grow(box_of(self), -1.0e-7)):
            if server.get_block_at(*pos) in sensitive:
                engine.on_entity_move(*pos, self)

    def can_pick_up(self, player) -> bool:
        """AbstractArrow.playerTouch and tryPickup"""
        return (self.in_ground and self.shake <= 0
                and (self.pickup == ALLOWED or (self.pickup == CREATIVE_ONLY and player.gamemode == "creative")))


def _blocks_of(box):
    return [(x, y, z) for x in range(math.floor(box[0]), math.floor(box[3]) + 1)
            for y in range(math.floor(box[1]), math.floor(box[4]) + 1)
            for z in range(math.floor(box[2]), math.floor(box[5]) + 1)]


def _targets(server):
    for player in server.get_online_players():
        if player.gamemode != "spectator" and not getattr(player, "_dead", False):
            yield player
    manager = server.entity_manager
    for mob in manager.of_kind("mob"):
        if mob.health > 0:
            yield mob
    yield from manager.of_kind("minecart")


_sensitive: frozenset | None = None


def _sensitive_states() -> frozenset:
    """Wooden buttons, pressure plates and tripwire"""
    global _sensitive
    if _sensitive is None:
        from .chunk_io import STATE_ID_TO_BLOCK
        _sensitive = frozenset(
            state for state, (name, _) in STATE_ID_TO_BLOCK.items()
            if name.endswith("_pressure_plate") or name == "minecraft:tripwire"
            or (name.endswith("_button") and "stone" not in name))
    return _sensitive


_BUTTONS = {("floor", 0): (6, 0, 5, 10, 2, 11), ("floor", 1): (5, 0, 6, 11, 2, 10),
            ("ceiling", 0): (6, 14, 5, 10, 16, 11), ("ceiling", 1): (5, 14, 6, 11, 16, 10),
            "north": (5, 6, 14, 11, 10, 16), "south": (5, 6, 0, 11, 10, 2),
            "west": (14, 6, 5, 16, 10, 11), "east": (0, 6, 5, 2, 10, 11)}


def in_button(server, pos) -> bool:
    """ButtonBlock.checkPressed: an arrow is in the button"""
    manager = getattr(server, "entity_manager", None)
    arrows = manager.of_kind("arrow") if manager is not None else ()
    if not arrows:
        return False
    from .chunk_io import STATE_ID_TO_BLOCK
    from .editing import get_world_block
    name, props = STATE_ID_TO_BLOCK.get(get_world_block(server, *pos) or 0, ("", {}))
    if not name.endswith("_button"):
        return False
    face, facing = props["face"], props["facing"]
    shape = _BUTTONS[facing if face == "wall" else (face, 0 if facing in ("east", "west") else 1)]
    box = tuple(pos[i % 3] + v / 16.0 for i, v in enumerate(shape))
    return any(_overlap(box, box_of(arrow)) for arrow in arrows)


# ---------------------------------------------------------------- shooting

def create(server, x: float, y: float, z: float, stack, weapon=None, owner=None) -> ArrowEntity:
    """ArrowItem.createArrow. The clients hear of it at the end of the entity tick; a packet handler sends it."""
    from .item_properties import get_enchantment_level
    one = stack.copy()
    one.count = 1
    arrow = ArrowEntity(server.get_next_entity_id(), x, y, z, one, weapon.copy() if weapon is not None else None, owner)
    if get_enchantment_level(weapon, "flame") > 0:
        arrow.fire_ticks = FLAME_TICKS
    server.entity_manager.add_entity(arrow)
    pending = getattr(server, "_pending_entity_spawns", None)
    if pending is not None:
        pending.append(arrow.entity_id)
    return arrow


def dispense(server, pos, direction, stack) -> ArrowEntity:
    """ProjectileDispenseBehavior: power 1.1, inaccuracy 6"""
    dx, dy, dz = direction
    arrow = create(server, pos[0] + 0.5 + dx * 0.7, pos[1] + 0.5 + dy * 0.7, pos[2] + 0.5 + dz * 0.7, stack)
    arrow.pickup = ALLOWED
    arrow.shoot(dx, dy, dz, 1.1, 6.0)
    return arrow


def find_ammo(conn):
    """Player.getProjectile: (slot, stack) from the hands, then the inventory. Creative players need none:
    (None, a new arrow). None when there is nothing to shoot."""
    from .inventory import ItemStack
    inventory = conn.inventory_obj
    for slot in (40, conn.selected_hotbar_slot, *range(36)):
        stack = inventory.get_slot(slot)
        if stack is not None and not stack.is_empty and is_arrow(stack.item_id):
            return slot, stack
    return (None, ItemStack("minecraft:arrow", 1)) if conn.gamemode == "creative" else None


async def shoot_bow(conn, server, using) -> bool:
    """BowItem.releaseUsing"""
    from handlers.play.entities import broadcast_entity_spawn
    from .item_properties import get_enchantment_level
    found = find_ammo(conn)
    power = bow_power(using.total - using.left)
    if found is None or power < 0.1:
        return False
    slot, ammo = found
    bow, creative = using.item, conn.gamemode == "creative"
    free = creative or (ammo.item_id == "minecraft:arrow" and get_enchantment_level(bow, "infinity") > 0)
    eyes = 1.27 if getattr(conn, "sneaking", False) else 1.62
    arrow = create(server, conn.x, conn.y + eyes - 0.1, conn.z, ammo, bow, conn)
    if free:
        arrow.pickup = CREATIVE_ONLY
    elif ammo.count > 1:
        ammo.count -= 1
    else:
        conn.inventory_obj.set_slot(slot, None)
    yaw, pitch = math.radians(conn.yaw), math.radians(conn.pitch)
    arrow.shoot(-math.sin(yaw) * math.cos(pitch), -math.sin(pitch), math.cos(yaw) * math.cos(pitch), power * 3.0, 1.0)
    mx, my, mz = getattr(conn, "last_motion", (0.0, 0.0, 0.0))
    arrow.vx, arrow.vy, arrow.vz = arrow.vx + mx, arrow.vy + (0.0 if conn.on_ground else my), arrow.vz + mz
    arrow.critical = power >= 1.0
    if not creative:
        from .item_properties import damage_held_item
        await damage_held_item(conn, server, slot=using.slot)
    await broadcast_entity_spawn(server, arrow)
    from handlers.play.item_use import SOUND_PLAYERS, _play, _sync_inventory
    await _play(server, conn, "entity.arrow.shoot", 1.0, 1.0 / (_rng.random() * 0.4 + 1.2) + power * 0.5, SOUND_PLAYERS)
    if not creative:
        await _sync_inventory(conn, server)
    return True


# ---------------------------------------------------------------- clients

def colour(arrow) -> int:
    """PotionContents.getColor of a tipped arrow, -1 for a plain one"""
    from .effects import EFFECT_COLOURS
    if not arrow.effects:
        return -1 if arrow.potion is None else -13083194
    weight = sum(e.amplifier + 1 for e in arrow.effects)
    parts = [sum(((EFFECT_COLOURS[e.effect] >> shift) & 255) * (e.amplifier + 1) for e in arrow.effects) // weight
             for shift in (16, 8, 0)]
    whole = 0xFF000000 | parts[0] << 16 | parts[1] << 8 | parts[2]
    return whole - (1 << 32)


def build_data(arrow) -> bytes:
    """Set Entity Data: 0 burning, 8 critical, 9 piercing, 10 the colour of the potion"""
    from protocol.data_types import write_ubyte, write_varint
    out = bytearray(write_varint(arrow.entity_id))
    out += write_ubyte(0) + write_varint(0) + write_ubyte(1 if arrow.fire_ticks > 0 else 0)
    out += write_ubyte(8) + write_varint(0) + write_ubyte(1 if arrow.critical else 0)
    if arrow.variant == "arrow":
        out += write_ubyte(10) + write_varint(1) + write_varint(colour(arrow))
    return bytes(out + write_ubyte(0xFF))


async def _send_velocity(server, entity, players) -> None:
    from protocol.data_types import write_short, write_varint
    from protocol.packet_map import get_clientbound_packet
    payload = write_varint(entity.entity_id) + b"".join(
        write_short(int(max(-3.9, min(3.9, v)) * 8000.0)) for v in (entity.vx, entity.vy, entity.vz))
    for conn in players:
        pid = get_clientbound_packet(conn.protocol_version, "entity_velocity")
        if pid is not None:
            await conn.send_packet(pid, payload)


def _watchers(server, entity) -> list:
    return [conn for conn in server.get_online_players() if entity.entity_id in conn.tracked_entities]


async def _sync(server, arrow) -> None:
    from handlers.play.entities import broadcast_teleport
    await broadcast_teleport(server, arrow)
    await _send_velocity(server, arrow, _watchers(server, arrow))


async def _remove(server, arrow) -> None:
    from handlers.play.entities import broadcast_entity_remove
    arrow.alive = False
    server.entity_manager.remove_entity(arrow.entity_id)
    await broadcast_entity_remove(server, [arrow.entity_id])


# ---------------------------------------------------------------- hits

async def run_event(server, kind: str, arrow, *values) -> None:
    if not arrow.alive:
        return
    if kind == "arrow_moved":
        await _sync(server, arrow)
    elif kind == "arrow_hit":
        await _hit_entity(server, arrow, *values)
    else:
        await _hit_block(server, arrow, *values)


async def _hit_entity(server, arrow, target) -> None:
    """AbstractArrow.onHitEntity"""
    from .animals import play_sound
    from .item_properties import get_enchantment_level
    from .vibrations import post
    owner, is_player = arrow.owner, hasattr(target, "inventory_obj")
    hit_at = arrow.x, arrow.y, arrow.z
    enderman = getattr(target, "mob_type", None) == "enderman"
    power = get_enchantment_level(arrow.weapon, "power")
    base = arrow.base_damage + (0.5 * power + 0.5 if power else 0.0)
    speed = math.sqrt(arrow.vx ** 2 + arrow.vy ** 2 + arrow.vz ** 2)
    damage = math.ceil(max(0.0, speed * base))
    if arrow.critical:
        damage += _rng.randrange(damage // 2 + 2)
    burning = getattr(target, "fire_ticks", 0)
    if arrow.fire_ticks > 0 and not enderman and target_burns(target):
        target.fire_ticks = max(burning, 100)
    if enderman:
        from .enderman import teleport
        hurt = any(teleport(target, server) for _ in range(64))
    elif is_player:
        hurt = await _hurt_player(server, arrow, target, damage)
    elif target.kind == "minecart":
        hurt = await _hurt_minecart(server, arrow, target, damage)
    else:
        hurt = await _hurt_mob(server, arrow, target, damage)
    if hurt and enderman:
        arrow.go_on()                               # it was not there any more
    elif hurt:
        lives = target.alive and (not getattr(target, "_dead", False) if is_player else
                                  target.kind == "mob" and target.health > 0)
        if lives:
            target.arrow_count = getattr(target, "arrow_count", 0) + 1
            await _push(server, arrow, target)
            await _apply_effects(server, arrow, target)
        if is_player and hasattr(owner, "inventory_obj") and target is not owner:
            from handlers.play.state import send_game_event
            await send_game_event(owner, 6, 0.0)    # ARROW_HIT_PLAYER: the ding
        await play_sound(server, arrow, "entity.arrow.hit", 1.0, 1.2 / (_rng.random() * 0.2 + 0.9), SOUND_NEUTRAL)
        await _remove(server, arrow)
    else:
        if hasattr(target, "fire_ticks"):
            target.fire_ticks = burning
        arrow.vx, arrow.vy, arrow.vz = arrow.vx * -0.1, arrow.vy * -0.1, arrow.vz * -0.1
        if arrow.vx ** 2 + arrow.vy ** 2 + arrow.vz ** 2 < 1.0e-7:
            if arrow.pickup == ALLOWED:
                server.entity_manager.create_item(arrow.x, arrow.y + 0.1, arrow.z, arrow.item.item_id, 1, arrow.item)
            await _remove(server, arrow)
        else:
            arrow.go_on()
            await _sync(server, arrow)
    post(server, "projectile_land", hit_at, arrow)


def target_burns(target) -> bool:
    return getattr(target, "gamemode", "") not in ("creative", "spectator") and hasattr(target, "fire_ticks")


def death_reason(arrow) -> str:
    """The reason _damage_player understands: who shot it"""
    owner = arrow.owner
    name = "arrow" if owner is None else (
        f"player:{owner.username}" if hasattr(owner, "inventory_obj") else owner.mob_type)
    return name + arrow.reason_suffix


async def _hurt_player(server, arrow, player, damage: float) -> bool:
    from handlers.play.join import _damage_player
    from .advancement_triggers import fire
    before = player.health + getattr(player, "absorption", 0.0)
    await _damage_player(player, damage, death_reason(arrow), server)
    if player.health + getattr(player, "absorption", 0.0) >= before:
        return False
    owner = arrow.owner
    from .wolf import owner_fights, owner_hurt
    owner_hurt(server, player, owner)
    if hasattr(owner, "inventory_obj"):
        owner_fights(server, owner, player)
        fire(owner, "player_hurt_entity", server, entity=player, damage="arrow", direct=arrow)
    elif owner is not None and player.health <= 0:
        fire(player, "entity_killed_player", server, entity=owner)
    return True


async def _hurt_mob(server, arrow, mob, damage: float) -> bool:
    from handlers.play.combat import _broadcast_entity_hurt, damage_mob
    from .advancement_triggers import fire
    owner, before = arrow.owner, mob.health + mob.absorption
    killed = damage_mob(server, mob, damage, source=owner, damage_type=arrow.damage_type, direct=arrow)
    if not killed and mob.health + mob.absorption >= before:
        return False
    if hasattr(owner, "inventory_obj"):
        fire(owner, "player_hurt_entity", server, entity=mob, damage="arrow", direct=arrow)
    await _broadcast_entity_hurt(server, mob.entity_id, mob.x, mob.z, attacker=owner, damage_type=arrow.damage_type,
                                 dead=killed, direct=arrow)
    return True


async def _hurt_minecart(server, arrow, cart, damage: float) -> bool:
    from handlers.play.entities import broadcast_entity_remove, broadcast_entity_spawn
    from .minecart import hurt_minecart
    owner = arrow.owner if hasattr(arrow.owner, "inventory_obj") else None
    dropped = hurt_minecart(server, cart, damage, getattr(owner, "gamemode", "") == "creative", owner)
    if dropped is not None:
        for stack in dropped:
            await broadcast_entity_spawn(server, stack)
        await broadcast_entity_remove(server, [cart.entity_id])
    return True


def _keeps(target) -> float:
    """What is left of a knockback with the target's resistance"""
    attributes = getattr(target, "attributes", None)
    return 1.0 if attributes is None else max(0.0, 1.0 - attributes.value("generic.knockback_resistance"))


def knocked(target, dx: float, dz: float, strength: float, motion: tuple | None = None) -> tuple[float, float, float]:
    """LivingEntity.knockback: the velocity of a player or mob afterwards. ``dx``, ``dz``: the direction, of length 1"""
    if motion is None:
        motion = (getattr(target, "last_motion", (0.0, 0.0, 0.0)) if hasattr(target, "inventory_obj")
                  else (target.vx, target.vy, target.vz))
    vx, vy, vz = motion
    strength *= _keeps(target)
    if strength > 0:
        vx, vz = vx / 2 + dx * strength, vz / 2 + dz * strength
        vy = min(0.4, max(vy, 0.0) / 2 + strength) if target.on_ground else vy
    return vx, vy, vz


async def send_motion(server, target, motion: tuple) -> None:
    if hasattr(target, "inventory_obj"):
        from types import SimpleNamespace
        vx, vy, vz = motion
        await _send_velocity(server, SimpleNamespace(entity_id=target.entity_id, vx=vx, vy=vy, vz=vz), [target])
    else:
        target.vx, target.vy, target.vz = motion
        target.on_ground, target.support = False, None


async def _push(server, arrow, target) -> None:
    """The knockback of the hit, and what Punch adds (doKnockback)"""
    from .item_properties import get_enchantment_level
    length = math.hypot(arrow.vx, arrow.vz)
    if length < 1.0e-4:
        return
    dx, dz = arrow.vx / length, arrow.vz / length
    punch = get_enchantment_level(arrow.weapon, "punch") * 0.6 * _keeps(target)
    vx, vy, vz = knocked(target, dx, dz, 0.4)
    if punch > 0:
        vx, vy, vz = vx + dx * punch, vy + 0.1, vz + dz * punch
    await send_motion(server, target, (vx, vy, vz))


async def _apply_effects(server, arrow, target) -> None:
    """Arrow.doPostHurtEffects and SpectralArrow.doPostHurtEffects"""
    from .effects import EffectInstance
    instances = [e.copy() for e in arrow.effects]
    if arrow.variant == "spectral_arrow":
        instances.append(EffectInstance("glowing", 0, 200))
    if not instances:
        return
    from handlers.play.effects import apply_effects, container_of
    if hasattr(target, "inventory_obj"):
        await apply_effects(target, instances)
        return
    from handlers.play.combat import _broadcast_entity_hurt, damage_mob
    for instance in instances:
        harms = "instant_health" if target.undead else "instant_damage"
        if instance.effect != harms:
            container_of(target).add(instance, target=target)
        elif target.health > 0 and damage_mob(server, target, 6.0 * (1 << instance.amplifier), source=arrow.owner,
                                              damage_type="minecraft:indirect_magic", direct=arrow):
            await _broadcast_entity_hurt(server, target.entity_id, target.x, target.z, attacker=arrow.owner,
                                         damage_type="minecraft:indirect_magic", dead=True, direct=arrow)


async def _hit_block(server, arrow, pos, face: str, point) -> None:
    from .animals import play_sound
    from .chunk_io import STATE_ID_TO_BLOCK
    from .vibrations import post_at_block
    state = server.get_block_at(*pos) or 0
    await _on_projectile_hit(server, arrow, pos, face, point, *STATE_ID_TO_BLOCK.get(state, ("minecraft:air", {})))
    await play_sound(server, arrow, "entity.arrow.hit", 1.0, 1.2 / (_rng.random() * 0.2 + 0.9), SOUND_NEUTRAL)
    post_at_block(server, "projectile_land", pos, arrow, state)
    await _sync(server, arrow)


async def _on_projectile_hit(server, arrow, pos, face: str, point, name: str, props: dict) -> None:
    """BlockState.onProjectileHit of the blocks that react to an arrow"""
    from .advancement_triggers import fire
    from .simple_interactions import _set, _sound, _with, ring_bell
    kind, player = name.removeprefix("minecraft:"), arrow.owner if hasattr(arrow.owner, "inventory_obj") else None
    rules = getattr(server, "gamerules", None) or {}
    allowed = player is not None or rules.get("mobGriefing", True)      # Projectile.mayInteract
    if kind == "target":
        strength = target_strength(pos, face, point)
        engine = getattr(server, "redstone_engine", None)
        if engine is not None:
            engine.on_projectile_hit(*pos, strength, 20 if arrow.kind == "arrow" else 8)
        if player is not None:
            fire(player, "target_hit", server, entity=arrow, strength=strength)
    elif kind == "bell":
        await ring_bell(server, pos, face, point[1] - pos[1], name, props, player)
    elif kind in ("amethyst_block", "budding_amethyst"):
        await _sound(server, pos, "block.amethyst_block.hit", 1.0, 0.5 + _rng.random() * 1.2)
        await _sound(server, pos, "block.amethyst_block.chime", 1.0, 0.5 + _rng.random() * 1.2)
    elif kind == "chorus_flower" and allowed and rules.get("projectilesCanBreakBlocks", True):
        from handlers.play.blocks import _broadcast_block_break_effect
        from .inventory import ItemStack
        from .simple_interactions import _pop
        await _broadcast_block_break_effect(server, None, *pos, server.get_block_at(*pos))
        await _set(server, *pos, 0)
        await _pop(server, *pos, ItemStack("minecraft:chorus_flower", 1))
    elif arrow.fire_ticks > 0:
        lightable = props.get("lit") == "false" and props.get("waterlogged") != "true"
        if kind == "tnt" and allowed:
            from .block_behavior import TNTBehavior
            await TNTBehavior.on_projectile_hit(player, server, *pos)
        elif lightable and (kind.endswith(("candle", "candle_cake"))
                            or (allowed and kind in ("campfire", "soul_campfire"))):
            await _set(server, *pos, _with(server.get_block_at(*pos), lit="true"))


def target_strength(pos, face: str, point) -> int:
    """TargetBlock.getRedstoneStrength"""
    off = [abs(point[i] - pos[i] - 0.5) for i in range(3)]
    flat = {"down": 1, "up": 1, "north": 2, "south": 2, "west": 0, "east": 0}[face]
    furthest = max(off[i] for i in range(3) if i != flat)
    return max(1, math.ceil(15.0 * max(0.0, min(1.0, (0.5 - furthest) / 0.5))))
