"""What llamas spit (vanilla 1.21.1 LlamaSpit). It flies like an arrow: world/arrows.py. It is not saved."""

from __future__ import annotations

import math

from . import arrows

SIZE, GRAVITY, DRAG, DAMAGE = 0.25, 0.06, 0.99, 1.0


class SpitEntity(arrows.ArrowEntity):
    damage_type, reason_suffix = "minecraft:spit", "的口水"

    def __init__(self, entity_id: int, x: float, y: float, z: float, owner=None):
        super().__init__(entity_id, x, y, z, owner=owner)
        self.kind = self.variant = "llama_spit"
        self.metadata = {"mob_type": "llama_spit"}
        self.profile = {"height": SIZE}
        self.pickup = arrows.DISALLOWED

    def tick(self, server) -> None:
        if not self.begin_tick(server):
            return
        from .block_shapes import raycast
        from .mob_physics import in_water
        events = server.entity_manager.mob_events
        start, way = (self.x, self.y, self.z), (self.vx, self.vy, self.vz)
        end = tuple(at + by for at, by in zip(start, way))
        hit = raycast(server.get_block_at, start, end)
        target = self._find_target(server, start, end if hit is None else hit[2])
        if target is not None:                      # it flies on
            events.append(("spit_hit", self, target))
        elif hit is not None:
            events.append(("spit_block", self, *hit))
            self.alive = False
            return
        if in_water(self, server) or not any(_is_air(server.get_block_at(*pos)) for pos in
                                                arrows._blocks_of(arrows.box_of(self))):
            self.alive = False
            return
        self.vx, self.vy, self.vz = way[0] * DRAG, way[1] * DRAG - GRAVITY, way[2] * DRAG
        self._turn()
        self.x, self.y, self.z = end


def _is_air(state) -> bool:
    from .random_ticks import _name_props
    return not state or _name_props(state)[0] in ("minecraft:air", "minecraft:cave_air", "minecraft:void_air")


def spit_at(mob, target, server) -> SpitEntity:
    """Llama.spit"""
    from .animals import _announce
    from .horse import _sound
    from .hunting import eyes_of
    from .mob_physics import width_of
    yaw, far = math.radians(mob.yaw), (width_of(mob) + 1.0) * 0.5
    spit = SpitEntity(server.get_next_entity_id(), mob.x - far * math.sin(yaw), mob.y + eyes_of(mob) - 0.1,
                      mob.z + far * math.cos(yaw), mob)
    box = arrows.box_of(target)
    dx, dy, dz = target.x - mob.x, box[1] + (box[4] - box[1]) / 3.0 - spit.y, target.z - mob.z
    spit.shoot(dx, dy + math.hypot(dx, dz) * 0.2, dz, 1.5, 10.0)
    server.entity_manager.add_entity(spit)
    _announce(server, spit)
    _sound(mob, server, "entity.llama.spit", 1.0, 1.0 + (arrows._rng.random() - arrows._rng.random()) * 0.2)
    return spit


async def run_event(server, kind: str, spit, *values) -> None:
    from .vibrations import post, post_at_block
    if kind == "spit_block":
        pos, face, point = values
        from .chunk_io import STATE_ID_TO_BLOCK
        state = server.get_block_at(*pos) or 0
        await arrows._on_projectile_hit(server, spit, pos, face, point,
                                        *STATE_ID_TO_BLOCK.get(state, ("minecraft:air", {})))
        post_at_block(server, "projectile_land", pos, spit, state)
        return
    target, = values
    if hasattr(target, "inventory_obj"):
        hurt = await arrows._hurt_player(server, spit, target, DAMAGE)
        lives = not getattr(target, "_dead", False)
    elif target.kind == "minecart":
        await arrows._hurt_minecart(server, spit, target, DAMAGE)
        hurt = lives = False
    else:
        hurt = await arrows._hurt_mob(server, spit, target, DAMAGE)
        lives = target.health > 0
    if hurt and lives:
        await arrows._push(server, spit, target)
    post(server, "projectile_land", (target.x, target.y, target.z), spit)
