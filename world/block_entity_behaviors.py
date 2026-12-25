"""
Interactions of blocks with block entities (block audit 1e-2): sign text, chiseled
bookshelves, decorated pots, jukeboxes and lodestone compasses. The data is kept by
world/block_entities.py; each function follows the 1.21.1 method named in its docstring.
"""

from __future__ import annotations

import math
import random
import re

from .block_entities import (broadcast_block_entity, ensure, sign_has_message, sign_side)
from .simple_interactions import (_Use, _consume, _event, _held, _item_used, _name_props, _set, _sound, _state, _sync, _with)

_SIGN_APPLICATORS = {"minecraft:glow_ink_sac", "minecraft:ink_sac", "minecraft:honeycomb"}
_DYES = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan",
         "purple", "blue", "brown", "green", "red", "black")
_YROT = {"south": 0.0, "west": 90.0, "north": 180.0, "east": 270.0}      # Direction.toYRot
# WallSignBlock.getSignHitboxCenterPosition: the centre of its shape (WallSignBlock.AABBS)
_WALL_SIGN_CENTER = {"north": (0.5, 0.5, 0.9375), "south": (0.5, 0.5, 0.0625),
                     "west": (0.9375, 0.5, 0.5), "east": (0.0625, 0.5, 0.5)}
_FORMATTING = re.compile("(?i)\u00a7[0-9A-FK-OR]")                         # ChatFormatting.STRIP_FORMATTING_PATTERN


def _may_build(conn) -> bool:
    """Player.mayBuild."""
    return conn.gamemode not in ("adventure", "spectator")


async def _add_or_drop(conn, server, stack) -> None:
    """Inventory.add, else Player.drop."""
    inv = getattr(conn, "inventory_obj", None)
    left = inv.add_item(stack) if inv is not None else stack.count
    if left > 0:
        dropped = stack.copy()
        dropped.count = left
        entity = server.entity_manager.create_item(conn.x, conn.y + 1.3, conn.z, item_name=dropped.item_id,
                                                   count=left, stack=dropped)
        from handlers.play.entities import broadcast_entity_spawn
        await broadcast_entity_spawn(server, entity)
    await _sync(conn)


def _take_one(conn, held):
    """ItemStack.consumeAndReturn(1, player): one item, the stack is unchanged in creative."""
    one = held.copy()
    one.count = 1
    return one


# ---------------------------------------------------------------- signs

def is_facing_front_text(conn, name: str, props: dict, pos) -> bool:
    """SignBlockEntity.isFacingFrontText."""
    short = name.split(":")[-1]
    wall = "_wall_" in short or short.endswith("wall_sign")
    center = _WALL_SIGN_CENTER.get(props.get("facing"), (0.5, 0.5, 0.5)) if wall and "hanging" not in short \
        else (0.5, 0.5, 0.5)
    if "rotation" in props:
        y_rot = int(props["rotation"]) * 22.5               # RotationSegment.convertToDegrees
    else:
        y_rot = _YROT.get(props.get("facing"), 0.0)
    dx = conn.x - (pos[0] + center[0])
    dz = conn.z - (pos[2] + center[2])
    angle = math.degrees(math.atan2(dz, dx)) - 90.0
    diff = (angle - y_rot) % 360.0                         # Mth.degreesDifferenceAbs
    return min(diff, 360.0 - diff) <= 90.0


def _editor_blocks(server, conn, sign) -> bool:
    """SignBlock.otherPlayerIsEditingSign (after SignBlockEntity.clearInvalidPlayerWhoMayEdit)."""
    editor = getattr(sign, "editor", None)
    if editor is None or editor == conn.uuid:
        return False
    for player in server.get_online_players():
        if player.uuid == editor:
            return False if _too_far(player, sign) else True
    sign.editor = None
    return False


def _too_far(player, sign) -> bool:
    """Player.canInteractWithBlock(pos, 4.0) fails."""
    pos = getattr(sign, "position", None)
    if pos is None:
        return False
    eye = (player.x, player.y + 1.62, player.z)
    nearest = [min(max(eye[i], pos[i]), pos[i] + 1) for i in range(3)]
    reach = 4.5 + 4.0
    return sum((eye[i] - nearest[i]) ** 2 for i in range(3)) >= reach * reach


async def open_sign_editor(conn, server, pos, sign, front: bool) -> None:
    """SignBlock.openTextEdit: this player may edit, and the client opens the editor."""
    from protocol.data_types import write_boolean, write_position
    from protocol.packet_map import get_clientbound_packet
    sign.editor = conn.uuid
    sign.position = tuple(pos)
    pid = get_clientbound_packet(getattr(conn, "protocol_version", 767), "open_sign_entity")
    if pid is not None:
        await conn.send_packet(pid, write_position(*pos) + write_boolean(front))


async def _apply_to_sign(conn, server, pos, sign, item_id: str, front: bool) -> bool:
    """SignApplicator.canApplyToSign + tryApplyToSign (dye, glow ink sac, ink sac, honeycomb)."""
    side = sign_side(sign, front)
    if item_id == "minecraft:honeycomb":                    # HoneycombItem: an empty sign can be waxed too
        if sign.extra.get("waxed"):
            return False
        sign.extra["waxed"] = True
        from handlers.play.blocks import _broadcast_world_event
        await _broadcast_world_event(server, 3003, *pos)    # LevelEvent.PARTICLES_AND_SOUND_WAX_ON
        return True
    if not sign_has_message(sign, front):
        return False
    if item_id == "minecraft:glow_ink_sac":
        if side.get("glowing"):
            return False
        side["glowing"] = True
        await _sound(server, pos, "item.glow_ink_sac.use")
    elif item_id == "minecraft:ink_sac":
        if not side.get("glowing"):
            return False
        side["glowing"] = False
        await _sound(server, pos, "item.ink_sac.use")
    else:
        color = item_id.split(":")[-1][:-len("_dye")]
        if side.get("color", "black") == color:
            return False
        side["color"] = color
        await _sound(server, pos, "item.dye.use")
    return True


class Sign(_Use):
    """SignBlock.useItemOn / useWithoutItem (click events on sign text are not run)."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        pos = (x, y, z)
        sign = ensure(x, y, z, name)
        sign.position = pos
        held = _held(conn)
        front = is_facing_front_text(conn, name, props, pos)
        if held is not None and _is_applicator(held.item_id) and _may_build(conn) \
                and not sign.extra.get("waxed") and not _editor_blocks(server, conn, sign):
            used = held.item_id
            if await _apply_to_sign(conn, server, pos, sign, used, front):
                await broadcast_block_entity(server, pos)
                _event(server, "block_change", pos, conn, state)
                await _consume(conn)
                _item_used(conn, server, pos, used)
                return True
        # useWithoutItem
        if sign.extra.get("waxed"):
            kind = "hanging_sign" if "hanging" in name else "sign"
            await _sound(server, pos, f"block.{kind}.waxed_interact_fail")
            return True
        if not _editor_blocks(server, conn, sign) and _may_build(conn):
            await open_sign_editor(conn, server, pos, sign, front)
            return True
        return False


def _is_applicator(item_id: str) -> bool:
    return item_id in _SIGN_APPLICATORS or (item_id.endswith("_dye") and item_id.split(":")[-1][:-4] in _DYES)


async def handle_update_sign(conn, payload: bytes, server) -> None:
    """ServerGamePacketListenerImpl.handleSignUpdate + SignBlockEntity.updateSignText."""
    from protocol.data_types import read_boolean, read_position, read_string
    from .block_behavior import container_manager
    pos, offset = read_position(payload, 0)
    front, offset = read_boolean(payload, offset)
    lines = []
    for _ in range(4):
        line, offset = read_string(payload, offset)
        lines.append(_FORMATTING.sub("", line[:384]))
    sign = container_manager.get_container(*pos)
    state = _state(server, *pos)
    if sign is None or sign.type not in ("sign", "hanging_sign") or state is None \
            or not _name_props(state)[0].endswith("_sign"):
        return
    if sign.extra.get("waxed") or getattr(sign, "editor", None) != conn.uuid:
        return                                             # "tried to change non-editable sign"
    sign_side(sign, front)["messages"] = lines
    sign.editor = None
    await broadcast_block_entity(server, pos)


async def on_block_entity_placed(conn, server, name: str, pos) -> None:
    """BaseEntityBlock.newBlockEntity; for signs SignItem.updateCustomBlockEntityTag opens the
    front text editor for the player that placed it."""
    from .block_entities import block_entity_type
    entity = ensure(*pos, name)
    if entity is not None and block_entity_type(name) in ("sign", "hanging_sign"):
        await open_sign_editor(conn, server, pos, entity, True)


async def on_block_entity_removed(server, name: str, pos, entity) -> None:
    """Removal side effects other than dropping the items: a jukebox stops its song, a beacon
    plays its deactivation sound (BeaconBlockEntity.setRemoved)."""
    if entity is not None and entity.type == "lectern":
        from .lectern import _close_for, _viewers
        for viewer in _viewers(server, pos):           # LecternMenu.stillValid fails
            await _close_for(viewer)
    if entity is not None and entity.type == "beacon" and hasattr(server, "play_sound"):
        await server.play_sound(pos, "minecraft:block.beacon.deactivate", 1.0, 1.0, 4)
    if entity is not None and entity.type == "jukebox" and any(i is not None and not i.is_empty
                                                               for i in entity.items):
        from handlers.play.blocks import _broadcast_world_event
        await _broadcast_world_event(server, 1011, *pos)    # JukeboxSongPlayer.stop


# ---------------------------------------------------------------- chiseled bookshelf

def _bookshelf_books() -> set:
    from protocol.gamedata import load_data
    from .inventory import protocol_id_to_item_name
    tag = load_data("tags_767.json")["minecraft:item"]["minecraft:bookshelf_books"]
    return {protocol_id_to_item_name(i) for i in tag}


_BOOKS: set | None = None


def bookshelf_slot(facing: str, face: int, cursor) -> int | None:
    """ChiseledBookShelfBlock.getHitSlot: only the front face, 3 columns by 2 rows."""
    side = {2: "north", 3: "south", 4: "west", 5: "east"}.get(face)
    if side != facing or cursor is None:
        return None
    x, y, z = cursor
    u = {"north": 1.0 - x, "south": x, "west": z, "east": 1.0 - z}[side]
    column = 0 if u < 0.375 else 1 if u < 0.6875 else 2
    row = 0 if y >= 0.5 else 1
    return column + row * 3


class ChiseledBookshelf(_Use):
    """ChiseledBookShelfBlock.useItemOn / useWithoutItem."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        global _BOOKS
        if _BOOKS is None:
            _BOOKS = _bookshelf_books()
        slot = bookshelf_slot(props.get("facing"), face, getattr(conn, "use_cursor", None))
        if slot is None:
            return False
        shelf = ensure(x, y, z, name)
        occupied = props.get(f"slot_{slot}_occupied") == "true"
        held = _held(conn)
        if held is not None and held.item_id in _BOOKS and not occupied:
            book = _take_one(conn, held)
            shelf.items[slot] = book
            await _consume(conn)
            filled = _with(state, **{f"slot_{slot}_occupied": "true"})
            await _set(server, x, y, z, filled)
            _event(server, "block_change", (x, y, z), None, filled)   # ChiseledBookShelfBlockEntity.updateState
            enchanted = book.item_id == "minecraft:enchanted_book"
            await _sound(server, (x, y, z), "block.chiseled_bookshelf.insert" + (".enchanted" if enchanted else ""))
            return True
        if not occupied:
            return True                                     # CONSUME
        book = shelf.items[slot]
        shelf.items[slot] = None
        emptied = _with(state, **{f"slot_{slot}_occupied": "false"})
        await _set(server, x, y, z, emptied)
        _event(server, "block_change", (x, y, z), None, emptied)
        if book is not None and not book.is_empty:
            enchanted = book.item_id == "minecraft:enchanted_book"
            await _sound(server, (x, y, z), "block.chiseled_bookshelf.pickup" + (".enchanted" if enchanted else ""))
            await _add_or_drop(conn, server, book)
        _event(server, "block_change", (x, y, z), conn)
        return True


# ---------------------------------------------------------------- decorated pot

class DecoratedPot(_Use):
    """DecoratedPotBlock.useItemOn / useWithoutItem: items go in one at a time, the pot wobbles."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        pot = ensure(x, y, z, name)
        held = _held(conn)
        inside = pot.items[0]
        empty = inside is None or inside.is_empty
        if held is not None and (empty or (inside.can_stack_with(held) and inside.count < inside.max_stack_size)):
            if empty:
                pot.items[0] = inside = _take_one(conn, held)
            else:
                inside.count += 1
            await _consume(conn)
            await self._wobble(server, (x, y, z), 0)        # WobbleStyle.POSITIVE
            await _sound(server, (x, y, z), "block.decorated_pot.insert", 1.0,
                         0.7 + 0.5 * inside.count / inside.max_stack_size)
            await broadcast_block_entity(server, (x, y, z))
            _event(server, "block_change", (x, y, z), conn)
            return True
        await _sound(server, (x, y, z), "block.decorated_pot.insert_fail")
        await self._wobble(server, (x, y, z), 1)            # WobbleStyle.NEGATIVE
        _event(server, "block_change", (x, y, z), conn)
        return True

    @staticmethod
    async def _wobble(server, pos, style: int) -> None:
        """DecoratedPotBlockEntity.wobble: block event 1 with the style's ordinal."""
        if hasattr(server, "_send_block_action"):
            await server._send_block_action(pos, "minecraft:decorated_pot", 1, style)


# ---------------------------------------------------------------- jukebox

def song_of(item_id: str) -> str | None:
    """The jukebox_playable song of a music disc (each disc's default component)."""
    short = item_id.split(":")[-1]
    if not short.startswith("music_disc_"):
        return None
    from protocol.gamedata import registry_index
    song = "minecraft:" + short[len("music_disc_"):]
    return song if song in registry_index("minecraft:jukebox_song") else None


class Jukebox(_Use):
    """JukeboxBlock.useItemOn (JukeboxPlayable.tryInsertIntoJukebox) / useWithoutItem
    (JukeboxBlockEntity.popOutTheItem)."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        from handlers.play.blocks import _broadcast_world_event
        box = ensure(x, y, z, name)
        if props.get("has_record") == "true":
            disc = box.items[0]
            box.items[0] = None
            stopped = _with(state, has_record="false")
            await _set(server, x, y, z, stopped)
            _event(server, "block_change", (x, y, z), None, stopped)  # notifyItemChangedInJukebox
            await _broadcast_world_event(server, 1011, x, y, z)      # JukeboxSongPlayer.stop
            if disc is not None and not disc.is_empty:
                entity = server.entity_manager.create_item(
                    x + 0.5 + (random.random() - 0.5) * 0.7, y + 1.01 + (random.random() - 0.5) * 0.7,
                    z + 0.5 + (random.random() - 0.5) * 0.7, item_name=disc.item_id, count=disc.count, stack=disc)
                entity.pickup_delay = 10
                from handlers.play.entities import broadcast_entity_spawn
                await broadcast_entity_spawn(server, entity)
            return True
        held = _held(conn)
        song = song_of(held.item_id) if held is not None else None
        if song is None:
            return False
        disc = held.item_id
        box.items[0] = _take_one(conn, held)
        await _consume(conn)
        playing = _with(state, has_record="true")
        await _set(server, x, y, z, playing)
        _event(server, "block_change", (x, y, z), None, playing)      # notifyItemChangedInJukebox
        _event(server, "block_change", (x, y, z), conn, state)        # tryInsertIntoJukebox
        from protocol.gamedata import registry_index
        await _broadcast_world_event(server, 1010, x, y, z, registry_index("minecraft:jukebox_song")[song])
        _item_used(conn, server, (x, y, z), disc)
        return True


# ---------------------------------------------------------------- lodestone

class Lodestone(_Use):
    """CompassItem.useOn on a lodestone: the compass points at it (lodestone_tracker)."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        held = _held(conn)
        if held is None or held.item_id != "minecraft:compass":
            return False
        await _sound(server, (x, y, z), "item.lodestone_compass.lock", 1.0, 1.0)
        _item_used(conn, server, (x, y, z), "minecraft:compass")
        tracker = {"dimension": "minecraft:overworld", "pos": [x, y, z], "tracked": True}
        if conn.gamemode != "creative" and held.count == 1:
            held.nbt = dict(held.nbt or {}, lodestone_tracker=tracker)
            await _sync(conn)
            return True
        compass = held.copy()
        compass.count = 1
        compass.nbt = dict(compass.nbt or {}, lodestone_tracker=tracker)
        await _consume(conn)
        await _add_or_drop(conn, server, compass)
        return True


# ---------------------------------------------------------------- campfire

# RecipeType.CAMPFIRE_COOKING in 1.21.1 (data/minecraft/recipe/*_from_campfire_cooking.json): all 600 ticks.
# Only used when world/data/recipes.json is missing.
CAMPFIRE_RECIPES = {
    "minecraft:beef": "minecraft:cooked_beef", "minecraft:chicken": "minecraft:cooked_chicken",
    "minecraft:cod": "minecraft:cooked_cod", "minecraft:salmon": "minecraft:cooked_salmon",
    "minecraft:mutton": "minecraft:cooked_mutton", "minecraft:porkchop": "minecraft:cooked_porkchop",
    "minecraft:rabbit": "minecraft:cooked_rabbit", "minecraft:potato": "minecraft:baked_potato",
    "minecraft:kelp": "minecraft:dried_kelp",
}
CAMPFIRE_COOK_TIME = 600


def campfire_recipe(item_id: str):
    """(result, cooking time) of the campfire_cooking recipe for an item (world/data/recipes.json), or None."""
    from .crafting import vanilla_recipes
    if vanilla_recipes.loaded:
        recipe = vanilla_recipes.cooking_recipe("campfire_cooking", item_id)
        return None if recipe is None else (recipe["result"][0], recipe["cookingtime"])
    result = CAMPFIRE_RECIPES.get(item_id)
    return None if result is None else (result, CAMPFIRE_COOK_TIME)


def _campfire_times(fire) -> tuple[list, list]:
    times = fire.extra.setdefault("times", [0, 0, 0, 0])           # CookingTimes
    totals = fire.extra.setdefault("totals", [0, 0, 0, 0])         # CookingTotalTimes
    return times, totals


class Campfire(_Use):
    """CampfireBlock.useItemOn: food with a campfire recipe goes into a free slot
    (CampfireBlockEntity.getCookableRecipe / placeFood)."""

    async def handle(self, conn, server, x, y, z, face, state, name, props):
        fire = ensure(x, y, z, name)
        held = _held(conn)
        recipe = None if held is None else campfire_recipe(held.item_id)
        if recipe is None:
            return False
        free = [i for i, stack in enumerate(fire.items) if stack is None or stack.is_empty]
        if not free:
            return True                                     # a recipe but no free slot: CONSUME
        times, totals = _campfire_times(fire)
        slot = free[0]
        totals[slot] = recipe[1]
        times[slot] = 0
        fire.items[slot] = _take_one(conn, held)
        _event(server, "block_change", (x, y, z), conn, state)
        await _consume(conn)
        await broadcast_block_entity(server, (x, y, z))
        return True


async def tick_campfire(server, pos, fire) -> None:
    """CampfireBlockEntity.cookTick (lit) / cooldownTick (unlit)."""
    state = _state(server, *pos)
    if state is None:
        return
    name, props = _name_props(state)
    if not name.endswith("campfire"):
        return
    times, totals = _campfire_times(fire)
    if props.get("lit") != "true":
        for i in range(len(fire.items)):
            if times[i] > 0:
                times[i] = max(0, min(times[i] - 2, totals[i]))
        return
    changed = False
    for i, stack in enumerate(fire.items):
        if stack is None or stack.is_empty:
            continue
        times[i] += 1
        if times[i] < totals[i]:
            continue
        from .inventory import ItemStack
        recipe = campfire_recipe(stack.item_id)
        result = ItemStack(recipe[0] if recipe else stack.item_id, 1)
        fire.items[i] = None
        changed = True
        # Containers.dropItemStack: somewhere inside the block, a small upward push
        x, y, z = pos
        entity = server.entity_manager.create_item(x + 0.125 + random.random() * 0.75, y + random.random() * 0.75,
                                                   z + 0.125 + random.random() * 0.75, item_name=result.item_id,
                                                   count=1, stack=result)
        entity.vy = 0.2
        from handlers.play.entities import broadcast_entity_spawn
        await broadcast_entity_spawn(server, entity)
        _event(server, "block_change", pos, None, state)
    if changed:
        await broadcast_block_entity(server, pos)


_TICKS = [0]


async def tick_block_entities(server) -> None:
    """Server tick: campfires and crafters every tick, beacons every 80 ticks (BeaconBlockEntity.tick)."""
    from .block_behavior import container_manager
    from .beacon import tick_beacon
    _TICKS[0] += 1
    beacons = _TICKS[0] % 80 == 0
    for pos, entity in list(container_manager.containers.items()):
        if entity.type == "campfire":
            await tick_campfire(server, pos, entity)
        elif entity.type == "crafter" and entity.extra.get("crafting_ticks"):
            from .crafter import tick_crafter
            await tick_crafter(server, pos, entity)
        elif beacons and entity.type == "beacon":
            await tick_beacon(server, pos, entity)


def register(behaviors: dict) -> None:
    behaviors["minecraft:chiseled_bookshelf"] = ChiseledBookshelf()
    behaviors["minecraft:decorated_pot"] = DecoratedPot()
    behaviors["minecraft:jukebox"] = Jukebox()
    behaviors["minecraft:lodestone"] = Lodestone()
    fire = Campfire()
    behaviors["minecraft:campfire"] = fire
    behaviors["minecraft:soul_campfire"] = fire
    from .beacon import BeaconBehavior
    behaviors["minecraft:beacon"] = BeaconBehavior()


SIGN = Sign()
