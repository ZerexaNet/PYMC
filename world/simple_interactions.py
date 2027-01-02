"""
Simple block interactions that only change block states and items (block audit 1e-1):
flower pots, candle cakes, pumpkin carving, sweet berry bushes, cave vines, bee nests /
beehives, cauldrons, respawn anchor charging, the dragon egg, bells and end portal frames.

Each behaviour follows the 1.21.1 Block.useItemOn / useWithoutItem of the block named in
its docstring. on_use returning False means InteractionResult.PASS: the held item is then
used (placed) as usual. Hit positions come from conn.use_cursor (set by
handlers.play.blocks._use_item_on).
"""

from __future__ import annotations

import random

from .block_behavior import BlockBehavior


# ---------------------------------------------------------------- helpers

def _state(server, x, y, z):
    from .editing import get_world_block
    return get_world_block(server, x, y, z)


def _name_props(state):
    from .chunk_io import STATE_ID_TO_BLOCK
    return STATE_ID_TO_BLOCK.get(state or 0, ("minecraft:air", {}))


async def _set(server, x, y, z, state) -> None:
    from .editing import set_world_block
    from handlers.play.blocks import _broadcast_block_change
    set_world_block(server, x, y, z, state)
    await _broadcast_block_change(server, x, y, z, state)


def _with(state, **props) -> int:
    from .rs.core import with_props
    return with_props(state, **props)


def _default(name: str) -> int:
    from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    return BLOCK_NAME_TO_DEFAULT_STATE[name]


def _held(conn):
    inv = getattr(conn, "inventory_obj", None)
    if inv is None:
        return None
    stack = inv.get_held_item_from_slot(conn.selected_hotbar_slot)
    return None if stack is None or stack.is_empty else stack


async def _sync(conn) -> None:
    from .inventory import send_inventory_sync
    conn.inventory_state_id = getattr(conn, "inventory_state_id", 0) + 1
    await send_inventory_sync(conn)


async def _consume(conn, count: int = 1) -> None:
    """ItemStack.consume: one item fewer, except in creative."""
    if conn.gamemode == "creative":
        return
    held = _held(conn)
    if held is None:
        return
    held.count -= count
    if held.count <= 0:
        conn.inventory_obj.set_slot(conn.selected_hotbar_slot, None)
    await _sync(conn)


async def _give(conn, server, stack) -> None:
    """Vanilla "give back" (FlowerPotBlock / BeehiveBlock): into the empty hand, else
    Player.getInventory().add, dropping what does not fit (Player.drop)."""
    inv = getattr(conn, "inventory_obj", None)
    if inv is not None and _held(conn) is None:
        inv.set_slot(conn.selected_hotbar_slot, stack)
        await _sync(conn)
        return
    left = inv.add_item(stack) if inv is not None else stack.count
    if left > 0:
        dropped = stack.copy()
        dropped.count = left
        entity = server.entity_manager.create_item(conn.x, conn.y + 1.3, conn.z, item_name=dropped.item_id,
                                                   count=left, stack=dropped)
        from handlers.play.entities import broadcast_entity_spawn
        await broadcast_entity_spawn(server, entity)
    await _sync(conn)


async def _fill(conn, server, result) -> None:
    """ItemUtils.createFilledResult: the held item turns into result (bucket -> water bucket...)."""
    held = _held(conn)
    if conn.gamemode == "creative":
        inv = conn.inventory_obj
        if not any(s is not None and not s.is_empty and s.item_id == result.item_id and s.nbt == result.nbt
                   for s in inv.slots[:36]):
            await _give(conn, server, result)
        return
    if held is not None and held.count == 1:
        conn.inventory_obj.set_slot(conn.selected_hotbar_slot, result)
        await _sync(conn)
        return
    await _consume(conn)
    await _give(conn, server, result)


async def _pop(server, x, y, z, stack, offset=(0.5, 0.5, 0.5)) -> None:
    """Block.popResource / popResourceFromFace: an item entity at the block."""
    entity = server.entity_manager.create_item(x + offset[0], y + offset[1], z + offset[2],
                                               item_name=stack.item_id, count=stack.count, stack=stack)
    entity.vy = 0.1
    from handlers.play.entities import broadcast_entity_spawn
    await broadcast_entity_spawn(server, entity)


async def _sound(server, pos, sound: str, volume: float = 1.0, pitch: float = 1.0) -> None:
    if hasattr(server, "play_sound"):
        await server.play_sound(pos, "minecraft:" + sound, volume, pitch, 4)


def _event(server, event: str, pos, conn=None, state=None) -> None:
    """Level.gameEvent at a block, for sculk sensors (conn: who did it, state: the affected block)."""
    from .vibrations import post_at_block
    post_at_block(server, event, tuple(pos), conn, state)


def _item(name: str, count: int = 1, **nbt):
    from .inventory import ItemStack
    return ItemStack("minecraft:" + name, count, nbt=nbt or None)


async def _damage_shears(conn, server) -> None:
    if conn.gamemode != "creative":
        from .item_properties import damage_held_item
        await damage_held_item(conn, server)


class _Use(BlockBehavior):
    """A block whose use is handled by handle(conn, server, x, y, z, face, state, name, props)."""

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        state = _state(server, x, y, z)
        if state is None:
            return False
        name, props = _name_props(state)
        return bool(await self.handle(conn, server, x, y, z, face, state, name, props))

    def is_interactive(self) -> bool:
        return True


def _item_used(conn, server, pos, item_id: str) -> None:
    """The item_used_on_block criterion: the block took the item (useItemOn / Item.useOn). Opening or
    editing a block with something in the hand (useWithoutItem) is not that. Call it after the change."""
    from .advancement_triggers import fire
    from .inventory import ItemStack
    fire(conn, "item_used_on_block", server, item=ItemStack(item_id, 1), pos=pos)


# ---------------------------------------------------------------- flower pots

def _pot_contents():
    """FlowerPotBlock.POTTED_BY_CONTENT: plant block -> potted block (from blocks.json names)."""
    from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    out = {}
    for potted in BLOCK_NAME_TO_DEFAULT_STATE:
        if potted.startswith("minecraft:potted_"):
            plant = "minecraft:" + potted[len("minecraft:potted_"):]
            plant = {"minecraft:azalea_bush": "minecraft:azalea",
                     "minecraft:flowering_azalea_bush": "minecraft:flowering_azalea"}.get(plant, plant)
            out[plant] = potted
    return out


_POTS: dict | None = None


def potted_for(plant: str) -> str | None:
    global _POTS
    if _POTS is None:
        _POTS = _pot_contents()
    return _POTS.get(plant)


def plant_in(potted: str) -> str | None:
    global _POTS
    if _POTS is None:
        _POTS = _pot_contents()
    for plant, pot in _POTS.items():
        if pot == potted:
            return plant
    return None


class FlowerPot(_Use):
    """FlowerPotBlock.useItemOn / useWithoutItem."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        empty = name == "minecraft:flower_pot"
        potted = potted_for(held.item_id) if held is not None else None
        if potted is not None:
            if not empty:
                return True                   # CONSUME: a full pot takes nothing
            await _set(server, x, y, z, _default(potted))
            _event(server, "block_change", (x, y, z), conn)
            await _consume(conn)
            return True
        if empty:
            return True                       # useWithoutItem on an empty pot: CONSUME
        plant = plant_in(name)
        if plant is not None:
            await _give(conn, server, _item(plant.split(":")[1]))
        await _set(server, x, y, z, _default("minecraft:flower_pot"))
        _event(server, "block_change", (x, y, z), conn)
        return True


# ---------------------------------------------------------------- candle cakes

class CandleCake(_Use):
    """CandleCakeBlock: an empty hand on the lit candle puts it out; otherwise the cake is
    eaten (CakeBlock.eat) and the candle drops."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if held is not None and held.item_id in ("minecraft:flint_and_steel", "minecraft:fire_charge"):
            return False                      # the item lights it
        cursor = getattr(conn, "use_cursor", None)
        candle_hit = cursor is not None and cursor[1] > 0.5
        if candle_hit and held is None and props.get("lit") == "true":
            await _set(server, x, y, z, _with(state, lit="false"))
            await _sound(server, (x, y, z), "block.candle.extinguish")
            _event(server, "block_change", (x, y, z), conn)
            return True
        from .food import can_eat, feed
        if not can_eat(conn):
            return False                      # PASS
        feed(conn, 2, 0.4)
        from handlers.play.join import _send_update_health
        await _send_update_health(conn)
        _event(server, "eat", (x, y, z), conn)
        await _set(server, x, y, z, _with(_default("minecraft:cake"), bites="1"))
        await _pop(server, x, y, z, _item(name.split(":")[1][:-len("_cake")]))    # dropResources: the candle
        return True


# ---------------------------------------------------------------- pumpkin

_HORIZONTAL_FACES = {2: "north", 3: "south", 4: "west", 5: "east"}
_OPPOSITE = {"north": "south", "south": "north", "west": "east", "east": "west"}
_VEC = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}


class Pumpkin(_Use):
    """PumpkinBlock.useItemOn: shears carve it, facing the clicked side (or the player), and pop 4 seeds."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if held is None or held.item_id != "minecraft:shears":
            return False
        if face in _HORIZONTAL_FACES:
            facing = _HORIZONTAL_FACES[face]
        else:
            from .placement import horizontal_direction
            facing = _OPPOSITE[horizontal_direction(getattr(conn, "yaw", 0.0))]
        await _sound(server, (x, y, z), "block.pumpkin.carve")
        await _set(server, x, y, z, _with(_default("minecraft:carved_pumpkin"), facing=facing))
        dx, dz = _VEC[facing]
        await _pop(server, x, y, z, _item("pumpkin_seeds", 4), (0.5 + dx * 0.65, 0.1, 0.5 + dz * 0.65))
        await _damage_shears(conn, server)
        _event(server, "shear", (x, y, z), conn)
        return True


# ---------------------------------------------------------------- berries

async def pick_sweet_berries(server, x, y, z, state, who, kept: int = 0) -> None:
    """``who``: a player or a fox, which keeps one in its mouth"""
    count = 1 + random.randrange(2) + (1 if _name_props(state)[1]["age"] == "3" else 0) - kept
    if count > 0:
        await _pop(server, x, y, z, _item("sweet_berries", count))
    await _picked(server, x, y, z, "block.sweet_berry_bush.pick_berries", _with(state, age="1"), who)


async def pick_glow_berries(server, x, y, z, state, who) -> None:
    await _pop(server, x, y, z, _item("glow_berries"))
    await _picked(server, x, y, z, "block.cave_vines.pick_berries", _with(state, berries="false"), who)


async def _picked(server, x, y, z, sound: str, state, who) -> None:
    await _sound(server, (x, y, z), sound, 1.0, 0.8 + random.random() * 0.4)
    await _set(server, x, y, z, state)
    _event(server, "block_change", (x, y, z), who, state)


class SweetBerryBush(_Use):
    """SweetBerryBushBlock: age 2-3 drops 1-2 berries (+1 at age 3) and goes back to age 1."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        age = int(props.get("age", "0"))
        held = _held(conn)
        if age != 3 and held is not None and held.item_id == "minecraft:bone_meal":
            return False                      # bone meal grows it
        if age <= 1:
            return False
        await pick_sweet_berries(server, x, y, z, state, conn)
        return True


class CaveVines(_Use):
    """CaveVines.use: ripe vines drop one glow berry."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        if props.get("berries") != "true":
            return False
        await pick_glow_berries(server, x, y, z, state, conn)
        return True


# ---------------------------------------------------------------- beehives

class Beehive(_Use):
    """BeehiveBlock.useItemOn at honey level 5: shears give 3 honeycombs, a glass bottle a honey
    bottle; the level goes back to 0. (Bees are not angered: there are no bee entities.)"""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if props.get("honey_level") != "5" or held is None:
            return False
        used = held.item_id
        if held.item_id == "minecraft:shears":
            await _sound(server, (x, y, z), "block.beehive.shear")
            await _pop(server, x, y, z, _item("honeycomb", 3))
            await _damage_shears(conn, server)
            _event(server, "shear", (x, y, z), conn)
        elif held.item_id == "minecraft:glass_bottle":
            await _sound(server, (x, y, z), "item.bottle.fill")
            await _fill(conn, server, _item("honey_bottle"))
            _event(server, "fluid_pickup", (x, y, z), conn)
        else:
            return False
        await _set(server, x, y, z, _with(state, honey_level="0"))
        _item_used(conn, server, (x, y, z), used)
        return True


# ---------------------------------------------------------------- cauldrons

_FULL_BUCKETS = {"minecraft:water_bucket": ("minecraft:water_cauldron", "item.bucket.empty"),
                 "minecraft:lava_bucket": ("minecraft:lava_cauldron", "item.bucket.empty_lava"),
                 "minecraft:powder_snow_bucket": ("minecraft:powder_snow_cauldron", "item.bucket.empty_powder_snow")}
_BUCKET_OF = {"minecraft:water_cauldron": ("water_bucket", "item.bucket.fill"),
              "minecraft:lava_cauldron": ("lava_bucket", "item.bucket.fill_lava"),
              "minecraft:powder_snow_cauldron": ("powder_snow_bucket", "item.bucket.fill_powder_snow")}


def _is_water_potion(stack) -> bool:
    return stack.item_id == "minecraft:potion" and str((stack.nbt or {}).get("potion", "")).split(":")[-1] == "water"


class Cauldron(_Use):
    """CauldronInteraction: buckets fill and empty a cauldron, bottles take and add water."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if held is None:
            return False
        level = 3 if name == "minecraft:lava_cauldron" else int(props.get("level", "0"))
        # a full bucket into any cauldron (CauldronInteraction.emptyBucket)
        if held.item_id in _FULL_BUCKETS:     # registered in every cauldron's map, full ones included
            target, sound = _FULL_BUCKETS[held.item_id]
            new = _default(target) if target == "minecraft:lava_cauldron" else _with(_default(target), level="3")
            await _set(server, x, y, z, new)
            await _fill(conn, server, _item("bucket"))
            await _sound(server, (x, y, z), sound)
            _event(server, "fluid_place", (x, y, z))
            return True
        # an empty bucket out of a full cauldron (fillBucket)
        if held.item_id == "minecraft:bucket" and name in _BUCKET_OF and level == 3:
            bucket, sound = _BUCKET_OF[name]
            await _set(server, x, y, z, _default("minecraft:cauldron"))
            await _fill(conn, server, _item(bucket))
            await _sound(server, (x, y, z), sound)
            _event(server, "fluid_pickup", (x, y, z))
            return True
        # bottles: water out, water in
        if held.item_id == "minecraft:glass_bottle" and name == "minecraft:water_cauldron":
            await _fill(conn, server, _item("potion", potion="water"))
            lowered = _default("minecraft:cauldron") if level <= 1 else _with(state, level=str(level - 1))
            await _set(server, x, y, z, lowered)
            _event(server, "block_change", (x, y, z), None, lowered)      # LayeredCauldronBlock.lowerFillLevel
            await _sound(server, (x, y, z), "item.bottle.fill")
            _event(server, "fluid_pickup", (x, y, z))
            return True
        if _is_water_potion(held) and (name == "minecraft:cauldron"
                                       or (name == "minecraft:water_cauldron" and level < 3)):
            new = _with(_default("minecraft:water_cauldron"), level=str(level + 1 if name != "minecraft:cauldron"
                                                                           else 1))
            await _set(server, x, y, z, new)
            await _fill(conn, server, _item("glass_bottle"))
            await _sound(server, (x, y, z), "item.bottle.empty")
            _event(server, "fluid_place", (x, y, z))
            return True
        return False


# ---------------------------------------------------------------- respawn anchor

class RespawnAnchor(_Use):
    """RespawnAnchorBlock.useItemOn: glowstone adds a charge (up to 4). Using a charged anchor
    (setting the spawn point, exploding outside the Nether) belongs to batch 5."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        charges = int(props.get("charges", "0"))
        if held is None or held.item_id != "minecraft:glowstone" or charges >= 4:
            return False
        charged = _with(state, charges=str(charges + 1))
        await _set(server, x, y, z, charged)
        _event(server, "block_change", (x, y, z), conn, charged)
        await _consume(conn)
        await _sound(server, (x, y, z), "block.respawn_anchor.charge")
        _item_used(conn, server, (x, y, z), "minecraft:glowstone")
        return True


# ---------------------------------------------------------------- dragon egg

class DragonEgg(_Use):
    """DragonEggBlock.teleport: up to 1000 tries at a random spot within 15/7/15 blocks."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        for _ in range(1000):
            tx = x + random.randrange(16) - random.randrange(16)
            ty = y + random.randrange(8) - random.randrange(8)
            tz = z + random.randrange(16) - random.randrange(16)
            if not (-64 <= ty < 320):
                continue
            target = _state(server, tx, ty, tz)
            if target is not None and _name_props(target)[0] in (
                    "minecraft:air", "minecraft:cave_air", "minecraft:void_air"):
                from .blocks import AIR
                await _set(server, tx, ty, tz, state)
                await _set(server, x, y, z, AIR)
                return True
        return True


# ---------------------------------------------------------------- bell

class Bell(_Use):
    """BellBlock.onHit / isProperHit: rings when struck on its open sides."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        cursor = getattr(conn, "use_cursor", None)
        side = _SIDES[face] if 0 <= face < 6 else "up"
        return await ring_bell(server, (x, y, z), side, 0.0 if cursor is None else cursor[1], name, props, conn)


_SIDES = ("down", "up", "north", "south", "west", "east")


async def ring_bell(server, pos, side: str, height: float, name: str, props: dict, player) -> bool:
    """BellBlock.onHit: ``height`` is where the bell was struck, from the bottom of the block."""
    if side in ("up", "down") or height > 0.8124:
        return False
    axis = lambda d: "x" if d in ("west", "east") else "z"
    attachment = props.get("attachment", "floor")
    facing = props.get("facing", "north")
    proper = (attachment == "ceiling" or (attachment == "floor" and axis(facing) == axis(side))
              or (attachment in ("single_wall", "double_wall") and axis(facing) != axis(side)))
    if not proper:
        return False
    if hasattr(server, "_send_block_action"):
        await server._send_block_action(pos, name, 1, _SIDES.index(side))      # direction.get3DDataValue()
    await _sound(server, pos, "block.bell.use", 2.0, 1.0)
    _event(server, "block_change", pos, player)
    return True


# ---------------------------------------------------------------- end portal frame

class EndPortalFrame(_Use):
    """EnderEyeItem.useOn: an eye goes into an empty frame. Forming the portal is not done yet."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if held is None or held.item_id != "minecraft:ender_eye" or props.get("eye") == "true":
            return False
        await _set(server, x, y, z, _with(state, eye="true"))
        await _consume(conn)
        await _sound(server, (x, y, z), "block.end_portal_frame.fill")
        return True


def register(behaviors: dict) -> None:
    pot = FlowerPot()
    behaviors["minecraft:flower_pot"] = pot
    for potted in _pot_contents().values():
        behaviors[potted] = pot
    cake = CandleCake()
    from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    for name in BLOCK_NAME_TO_DEFAULT_STATE:
        if name.endswith("candle_cake"):
            behaviors[name] = cake
    behaviors["minecraft:pumpkin"] = Pumpkin()
    behaviors["minecraft:sweet_berry_bush"] = SweetBerryBush()
    vines = CaveVines()
    behaviors["minecraft:cave_vines"] = vines
    behaviors["minecraft:cave_vines_plant"] = vines
    hive = Beehive()
    behaviors["minecraft:beehive"] = hive
    behaviors["minecraft:bee_nest"] = hive
    cauldron = Cauldron()
    for name in ("cauldron", "water_cauldron", "lava_cauldron", "powder_snow_cauldron"):
        behaviors["minecraft:" + name] = cauldron
    behaviors["minecraft:respawn_anchor"] = RespawnAnchor()
    behaviors["minecraft:dragon_egg"] = DragonEgg()
    behaviors["minecraft:bell"] = Bell()
    behaviors["minecraft:end_portal_frame"] = EndPortalFrame()
