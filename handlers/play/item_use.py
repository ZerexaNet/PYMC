"""
Eating, drinking and drawing a bow: an item that is used over time (LivingEntity.startUsingItem ... completeUsingItem,
vanilla 1.21.1).

``begin`` answers Use Item, ``tick`` runs every game tick, ``release`` is the button let go (a bow shoots),
``stop`` ends the use early (another hotbar slot, death). ``conn.using`` holds the current use; ``conn.item_cooldowns``
maps an item to the ticks it cannot be used for. The hunger rules are in world/food.py.
"""

from __future__ import annotations

import math
import random

OFF_HAND_SLOT = 40
FLAG_USING, FLAG_OFF_HAND = 0x01, 0x02      # LivingEntity.DATA_LIVING_ENTITY_FLAGS
LIVING_FLAGS_INDEX, ARROW_COUNT_INDEX, ABSORPTION_INDEX = 8, 12, 15
SOUND_RECORDS, SOUND_NEUTRAL, SOUND_PLAYERS = 2, 6, 7
CHORUS_COOLDOWN = 20
BOW, BOW_TICKS = "minecraft:bow", 72000
GOAT_HORN, HORN_TICKS = "minecraft:goat_horn", 140
# items with their own use time (PotionItem, MilkBucketItem, HoneyBottleItem, OminousBottleItem)
DRINKS = {"minecraft:potion": 32, "minecraft:milk_bucket": 32, "minecraft:honey_bottle": 40,
          "minecraft:ominous_bottle": 32}

_rng = random.Random()


class Using:
    __slots__ = ("hand", "slot", "item", "total", "left")

    def __init__(self, hand: int, slot: int, item, total: int):
        self.hand, self.slot, self.item = hand, slot, item
        self.total = self.left = total


def use_ticks(item) -> int:
    """Item.getUseDuration of what can be eaten or drunk and of the bow, 0 for everything else."""
    from world.food import eat_ticks, food_of
    if item.item_id in DRINKS:
        return DRINKS[item.item_id]
    if item.item_id == BOW:
        return BOW_TICKS
    if item.item_id == GOAT_HORN:
        return HORN_TICKS
    food = food_of(item.item_id)
    return 0 if food is None else eat_ticks(food)


async def begin(conn, server, hand: int, slot: int, item) -> bool:
    """Item.use for food, drinks and the bow. False when the item is something else or cannot be used now."""
    from world.food import can_eat, food_of
    total = use_ticks(item)
    if total <= 0 or conn.gamemode == "spectator" or getattr(conn, "_dead", False):
        return False
    if getattr(conn, "item_cooldowns", {}).get(item.item_id, 0) > 0:
        return False
    if item.item_id == BOW:
        from world.arrows import find_ammo
        if find_ammo(conn) is None:
            return False
    elif item.item_id == GOAT_HORN:
        if getattr(conn, "using", None) is None:
            await _blow_horn(conn, server, item)
    elif item.item_id not in DRINKS and not can_eat(conn, food_of(item.item_id).get("can_always_eat", False)):
        return False
    if getattr(conn, "using", None) is not None:
        return True
    conn.using = Using(hand, slot, item, total)
    await _send_flags(conn, server)
    return True


async def _blow_horn(conn, server, item) -> None:
    """InstrumentItem.use: 256 blocks far; the player's own client plays it itself"""
    from world.goat import HORNS
    from world.vibrations import post
    name = str((item.nbt or {}).get("instrument", "")).removeprefix("minecraft:").removesuffix("_goat_horn")
    number = HORNS.index(name) if name in HORNS else 0
    await _play(server, conn, f"item.goat_horn.sound.{number}", 16.0, 1.0, SOUND_RECORDS, exclude=conn)
    post(server, "instrument_play", (conn.x, conn.y, conn.z), conn)
    await add_cooldown(conn, GOAT_HORN, HORN_TICKS)


def stop(conn) -> None:
    """LivingEntity.stopUsingItem; the next tick tells the clients."""
    if getattr(conn, "using", None) is not None:
        conn.using = None
        conn.using_ended = True


async def release(conn, server) -> None:
    """LivingEntity.releaseUsingItem: the button was let go; a drawn bow shoots."""
    using = getattr(conn, "using", None)
    stop(conn)
    if using is not None and using.item.item_id == BOW and not getattr(conn, "_dead", False):
        held = conn.inventory_obj.get_slot(using.slot)
        if held is not None and held.item_id == BOW:
            from world.arrows import shoot_bow
            using.item = held
            await shoot_bow(conn, server, using)


def _track_motion(conn) -> None:
    """ServerPlayer.getKnownMovement: how far the player moved in the last tick; not a teleport"""
    last, now = getattr(conn, "_motion_from", None), (conn.x, conn.y, conn.z)
    conn._motion_from = now
    motion = (0.0, 0.0, 0.0) if last is None else tuple(b - a for a, b in zip(last, now))
    conn.last_motion = motion if max(map(abs, motion)) < 4.0 else (0.0, 0.0, 0.0)


async def tick(conn, server) -> None:
    """LivingEntity.updatingUsingItem and ItemCooldowns.tick"""
    _track_motion(conn)
    if getattr(conn, "arrow_count", 0) > 0 or getattr(conn, "sent_arrow_count", 0) > 0:
        await _tick_arrow_count(conn, server)
    cooldowns = getattr(conn, "item_cooldowns", None)
    if cooldowns:
        for item_id in [name for name, left in cooldowns.items() if left <= 1]:
            del cooldowns[item_id]
        for item_id in cooldowns:
            cooldowns[item_id] -= 1
    using = getattr(conn, "using", None)
    if using is not None:
        held = conn.inventory_obj.get_slot(using.slot)
        if (held is None or held.is_empty or held.item_id != using.item.item_id or getattr(conn, "_dead", False)
                or conn.gamemode == "spectator" or (using.hand == 0 and using.slot != conn.selected_hotbar_slot)):
            stop(conn)
        else:
            using.item = held
            if using.item.item_id not in (BOW, GOAT_HORN) and using.total - using.left > int(using.total * 0.21875) and using.left % 4 == 0:
                await _use_sound(conn, server, using.item)
            using.left -= 1
            if using.left <= 0:
                await _complete(conn, server, using)
    if getattr(conn, "using_ended", False):
        conn.using_ended = False
        await _send_flags(conn, server)


def _is_drink(item) -> bool:
    return item.item_id in DRINKS


def _eating_sound(item) -> str:
    if item.item_id == "minecraft:honey_bottle":
        return "item.honey_bottle.drink"
    return "entity.generic.drink" if _is_drink(item) else "entity.generic.eat"


async def _play(server, conn, sound: str, volume: float, pitch: float, category: int, exclude=None) -> None:
    if hasattr(server, "play_sound"):           # play_sound takes a block position and adds a half
        await server.play_sound((conn.x - 0.5, conn.y - 0.5, conn.z - 0.5), "minecraft:" + sound, volume, pitch,
                                category, exclude=exclude)


async def _use_sound(conn, server, item) -> None:
    """LivingEntity.triggerItemUseEffects: the player's own client makes the sound itself."""
    if _is_drink(item):
        volume, pitch = 0.5, _rng.random() * 0.1 + 0.9
    else:
        volume, pitch = 0.5 + 0.5 * _rng.randrange(2), (_rng.random() - _rng.random()) * 0.2 + 1.0
    await _play(server, conn, _eating_sound(item), volume, pitch, SOUND_PLAYERS, exclude=conn)


# ---------------------------------------------------------------- the end of a use

async def _complete(conn, server, using: Using) -> None:
    """ServerPlayer.completeUsingItem"""
    from protocol.data_types import write_byte, write_int
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "entity_status")
    if pid is not None:
        await conn.send_packet(pid, write_int(conn.entity_id) + write_byte(9))
    conn.using = None
    conn.using_ended = True
    item = using.item
    if item.item_id == GOAT_HORN:
        return
    await _use_sound(conn, server, item)
    kind = item.item_id.removeprefix("minecraft:")
    if kind == "potion":
        await _drink_potion(conn, server, using)
    elif kind == "milk_bucket":
        await _drink_milk(conn, server, using)
    elif kind == "ominous_bottle":
        await _drink_ominous_bottle(conn, server, using)
    else:
        await _eat(conn, server, using)
    from world.vibrations import post
    post(server, "item_interact_finish", (conn.x, conn.y, conn.z), conn)
    await _sync_inventory(conn, server)
    from handlers.play.join import _send_update_health
    await _send_update_health(conn)


async def _eat(conn, server, using: Using) -> None:
    """Player.eat, with what ChorusFruitItem, SuspiciousStewItem and HoneyBottleItem add."""
    from handlers.play.effects import apply_effects, remove_effect
    from world.advancement_triggers import fire
    from world.effects import EffectInstance
    from world.food import feed, food_of
    from world.vibrations import post
    item, kind = using.item, using.item.item_id.removeprefix("minecraft:")
    food = food_of(kind)
    if kind == "suspicious_stew":
        await apply_effects(conn, [EffectInstance(str(e["id"]).removeprefix("minecraft:"), 0, int(e["duration"]))
                                   for e in item.nbt.get("suspicious_stew_effects", ())])
    feed(conn, food["nutrition"], food["saturation"])
    await _play(server, conn, "entity.player.burp", 0.5, _rng.random() * 0.1 + 0.9, SOUND_PLAYERS)
    fire(conn, "consume_item", server, item=item)
    await _play(server, conn, _eating_sound(item), 1.0, 1.0 + (_rng.random() - _rng.random()) * 0.4, SOUND_NEUTRAL)
    effects = [EffectInstance(e["id"], e["amplifier"], e["duration"]) for e in food.get("effects", ())
               if _rng.random() < e["probability"]]
    if effects:
        await apply_effects(conn, effects)
    post(server, "eat", (conn.x, conn.y, conn.z), conn)
    if kind == "honey_bottle":
        await remove_effect(conn, "poison")
        await _use_up(conn, server, using, "glass_bottle")
    else:
        await _use_up(conn, server, using, food.get("using_converts_to"))
    if kind == "chorus_fruit":
        await _chorus_teleport(conn, server)
        await add_cooldown(conn, item.item_id, CHORUS_COOLDOWN)


async def _drink_potion(conn, server, using: Using) -> None:
    from handlers.play.effects import apply_effects
    from world.advancement_triggers import fire
    from world.effects import potion_effects
    from world.vibrations import post
    fire(conn, "consume_item", server, item=using.item)
    await apply_effects(conn, potion_effects(str((using.item.nbt or {}).get("potion", "water"))))
    await _use_up(conn, server, using, "glass_bottle")
    post(server, "drink", (conn.x, conn.y, conn.z), conn)


async def _drink_milk(conn, server, using: Using) -> None:
    from handlers.play.effects import clear_effects
    from world.advancement_triggers import fire
    fire(conn, "consume_item", server, item=using.item)
    await clear_effects(conn)
    await _use_up(conn, server, using, "bucket")


async def _drink_ominous_bottle(conn, server, using: Using) -> None:
    from handlers.play.effects import apply_effects
    from world.advancement_triggers import fire
    from world.effects import EffectInstance
    fire(conn, "consume_item", server, item=using.item)
    await _play(server, conn, "item.ominous_bottle.dispose", 1.0, 1.0, SOUND_PLAYERS)
    amplifier = int((using.item.nbt or {}).get("ominous_bottle_amplifier", 0))
    await apply_effects(conn, [EffectInstance("bad_omen", amplifier, 120000, False, False, True)])
    await _use_up(conn, server, using, None)


async def _use_up(conn, server, using: Using, left_over: str | None) -> None:
    """ItemStack.consume(1): the container takes the slot of the last item, or goes to the inventory."""
    from world.inventory import ItemStack
    if conn.gamemode in ("creative", "spectator"):
        return
    inventory, item = conn.inventory_obj, using.item
    item.count -= 1
    result = ItemStack("minecraft:" + left_over, 1) if left_over else None
    if item.count <= 0:
        inventory.set_slot(using.slot, result)
    elif result is not None and inventory.add_item(result) > 0:             # Player.drop
        entity = server.entity_manager.create_item(conn.x, conn.y + 1.3, conn.z, item_name=result.item_id,
                                                   count=1, stack=result)
        from handlers.play.entities import broadcast_entity_spawn
        await broadcast_entity_spawn(server, entity)


async def _sync_inventory(conn, server) -> None:
    from world.inventory import send_inventory_sync
    from handlers.play.players import broadcast_player_equipment
    conn.inventory_state_id = getattr(conn, "inventory_state_id", 0) + 1
    await send_inventory_sync(conn)
    await broadcast_player_equipment(server, conn)


# ---------------------------------------------------------------- chorus fruit

async def _chorus_teleport(conn, server) -> None:
    """ChorusFruitItem: up to 16 tries within 8 blocks."""
    from world.vibrations import post
    for _ in range(16):
        x = conn.x + (_rng.random() - 0.5) * 16.0
        y = max(-64.0, min(319.0, conn.y + _rng.randrange(16) - 8))
        z = conn.z + (_rng.random() - 0.5) * 16.0
        landing = landing_y(server, x, y, z)
        if landing is None:
            continue
        old = (conn.x, conn.y, conn.z)
        from commands.vanilla.essentials import teleport
        await teleport(server, conn, x, landing, z)
        post(server, "teleport", old, conn)
        await _play(server, conn, "item.chorus_fruit.teleport", 1.0, 1.0, SOUND_PLAYERS)
        return


def landing_y(server, x: float, y: float, z: float) -> float | None:
    """LivingEntity.randomTeleport: down to the first solid block; None when a standing player does not
    fit there or would stand in a liquid."""
    from world.entities import _is_passable
    from world.fluids import tables
    bx, by, bz = math.floor(x), math.floor(y), math.floor(z)
    if server.get_block_at(bx, by, bz) is None:
        return None
    while by > -64 and _is_passable(server.get_block_at(bx, by - 1, bz)):
        by, y = by - 1, y - 1.0
    if by <= -64:
        return None
    fluid = tables().type
    for cx in range(math.floor(x - 0.3), math.floor(x + 0.3) + 1):
        for cz in range(math.floor(z - 0.3), math.floor(z + 0.3) + 1):
            for cy in range(math.floor(y), math.floor(y + 1.8) + 1):
                state = server.get_block_at(cx, cy, cz)
                if not _is_passable(state) or fluid[state]:
                    return None
    return y


async def add_cooldown(conn, item_id: str, ticks: int) -> None:
    """ItemCooldowns.addCooldown, and the grey sweep over the item on the client."""
    from protocol.data_types import write_varint
    from protocol.gamedata import item_ids
    from protocol.packet_map import get_clientbound_packet
    if getattr(conn, "item_cooldowns", None) is None:
        conn.item_cooldowns = {}
    conn.item_cooldowns[item_id] = ticks
    pid = get_clientbound_packet(conn.protocol_version, "set_cooldown")
    number = item_ids().get(item_id) if conn.protocol_version == 767 else None
    if pid is not None and number is not None:
        await conn.send_packet(pid, write_varint(number) + write_varint(ticks))


# ---------------------------------------------------------------- entity data

def living_flags(conn) -> int:
    using = getattr(conn, "using", None)
    if using is None:
        return 0
    return FLAG_USING | (FLAG_OFF_HAND if using.hand == 1 else 0)


async def _send_flags(conn, server) -> None:
    """Everyone sees the eating animation; the player's own client gets the same data."""
    from protocol.data_types import write_ubyte, write_varint
    await _send_data(conn, server, write_ubyte(LIVING_FLAGS_INDEX) + write_varint(0) + write_ubyte(living_flags(conn)))


async def _send_data(conn, server, entry: bytes) -> None:
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    payload = write_varint(conn.entity_id) + entry + write_ubyte(0xFF)
    for player in server.get_online_players():
        if player.protocol_version != 767:
            continue
        if player is conn or conn.entity_id in player.tracked_players:
            await player.send_packet(get_clientbound_packet(767, "entity_metadata"), payload)


async def _tick_arrow_count(conn, server) -> None:
    """The arrows that stick in the player (LivingEntity.DATA_ARROW_COUNT_ID)"""
    from protocol.data_types import write_ubyte, write_varint
    from world.monsters import tick_arrows
    if getattr(conn, "_dead", False):
        conn.arrow_count = 0
    if conn.arrow_count > 0:
        conn.arrow_time = getattr(conn, "arrow_time", 0)
        tick_arrows(conn)
    if conn.arrow_count != getattr(conn, "sent_arrow_count", 0):
        conn.sent_arrow_count = conn.arrow_count
        await _send_data(conn, server, write_ubyte(ARROW_COUNT_INDEX) + write_varint(1) + write_varint(conn.arrow_count))


async def send_absorption(conn) -> None:
    """The golden hearts (Player.DATA_PLAYER_ABSORPTION_ID), when they changed."""
    from protocol.data_types import write_float, write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    amount = float(getattr(conn, "absorption", 0.0))
    if amount == getattr(conn, "sent_absorption", 0.0) or conn.protocol_version != 767:
        return
    conn.sent_absorption = amount
    await conn.send_packet(get_clientbound_packet(767, "entity_metadata"),
                           write_varint(conn.entity_id) + write_ubyte(ABSORPTION_INDEX) + write_varint(3)
                           + write_float(amount) + write_ubyte(0xFF))
