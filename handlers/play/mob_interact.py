"""Right clicks on mobs, and spawn eggs (vanilla 1.21.1 Mob.interact, Animal/Cow/Sheep.mobInteract, SpawnEggItem)."""

from __future__ import annotations

import random

from world import animals

SOUND_PLAYERS = 7
_rng = random.Random()


def _held(conn, hand: int):
    from world.buckets import held_slot
    inventory = getattr(conn, "inventory_obj", None)
    stack = inventory.get_slot(held_slot(conn, hand)) if inventory is not None else None
    return None if stack is None or stack.is_empty else stack


async def _consume(conn, server, hand: int) -> None:
    """ItemStack.consume(1): not in creative."""
    from handlers.play.item_use import _sync_inventory
    from world.buckets import held_slot
    if conn.gamemode == "creative":
        return
    slot = held_slot(conn, hand)
    stack = conn.inventory_obj.get_slot(slot)
    stack.count -= 1
    if stack.count <= 0:
        conn.inventory_obj.set_slot(slot, None)
    await _sync_inventory(conn, server)


async def interact(conn, server, mob, hand: int) -> bool:
    """True when the click did something."""
    stack = _held(conn, hand)
    if mob.health <= 0 or (stack is None and mob.mob_type not in ("wolf", "cat", "parrot", "panda") and mob.saddlebags is None):
        return False
    use = _use_on_wolf if mob.mob_type == "wolf" else _use_on_cat if mob.cat is not None else _use_on_parrot if mob.mob_type == "parrot" else _use_on_panda if mob.panda is not None else _use_on_horse if mob.saddlebags is not None else _use
    done = await use(conn, server, mob, hand, stack)
    if done:
        from world.vibrations import post
        post(server, "entity_interact", (mob.x, mob.y, mob.z), conn)
    return done


async def _use(conn, server, mob, hand: int, stack) -> bool:
    if stack.item_id.endswith("_spawn_egg"):
        return await _spawn_child(conn, server, mob, hand, stack)
    if mob.animal is None:
        return False
    if mob.mob_type == "mooshroom" and mob.age >= 0:
        if stack.item_id == "minecraft:bowl":
            return await _fill_bowl(conn, server, mob, hand)
        if stack.item_id == "minecraft:shears":
            return await _shear_mooshroom(conn, server, mob, hand, stack)
    if mob.mob_type == "mooshroom" and mob.coat == "brown":
        from world.mooshroom import stew_of
        effect = stew_of(stack.item_id)
        if effect is not None:                      # one flower at a time: the client shows smoke for the next
            if mob.stew is None:
                mob.stew = effect
                await _consume(conn, server, hand)
                await animals.play_sound(server, mob, "entity.mooshroom.eat", 2.0, 1.0)
            return True
    if mob.mob_type in ("cow", "mooshroom", "goat") and stack.item_id == "minecraft:bucket" and mob.age >= 0:
        return await _milk(conn, server, mob, hand)
    if mob.mob_type == "sheep" and stack.item_id == "minecraft:shears":
        return await _shear(conn, server, mob, hand, stack)
    if animals.is_food(mob, stack.item_id):
        if mob.age == 0 and mob.in_love <= 0:
            await _consume(conn, server, hand)
            await _eating_sound(server, mob)
            animals.fall_in_love(mob, conn, server)
            await _swing(conn, server, hand)
            return True
        if mob.age < 0:                         # the client shows the particles itself
            await _consume(conn, server, hand)
            await _eating_sound(server, mob)
            animals.age_up(mob, animals.feeding_seconds(mob.age), True)
            return True
    if mob.mob_type == "sheep":
        return await _dye(conn, server, mob, hand, stack)
    return False


async def _use_on_wolf(conn, server, mob, hand: int, stack) -> bool:
    """Wolf.mobInteract, without the armor"""
    from world import wolf
    from world.food import food_of
    from world.workstations import dye_color
    item = stack.item_id if stack is not None else ""
    owned = wolf.is_owner(mob, conn)
    if not mob.tame:
        if item == "minecraft:bone" and mob.anger_ticks <= 0:
            await _consume(conn, server, hand)
            wolf.try_to_tame(mob, conn, server)
            await _swing(conn, server, hand)
            return True
        return stack is not None and await _use(conn, server, mob, hand, stack)
    if stack is not None:
        if animals.is_food(mob, item) and mob.health < mob.max_health:
            await _consume(conn, server, hand)
            mob.set_health(mob.health + 2.0 * (food_of(item) or {}).get("nutrition", 0.5))
            return True
        color = dye_color(item)
        if color is not None and owned and color != mob.collar:
            mob.collar = color
            await _consume(conn, server, hand)
            await _swing(conn, server, hand)
            return True
        if await _use(conn, server, mob, hand, stack):
            return True
    if owned:
        wolf.toggle_sitting(mob)
    return owned


async def _use_on_cat(conn, server, mob, hand: int, stack) -> bool:
    """Cat.mobInteract and Ocelot.mobInteract"""
    from world import cat, wolf
    from world.food import food_of
    from world.workstations import dye_color
    item = stack.item_id if stack is not None else ""
    food = animals.is_food(mob, item)
    if mob.mob_type == "ocelot":
        if (food and not mob.cat.trusting and mob.tempted
                and mob.distance_squared_to(conn.x, conn.y, conn.z) < 9.0):
            await _consume(conn, server, hand)
            cat.try_to_trust(mob, server)
            await _swing(conn, server, hand)
            return True
        return stack is not None and await _use(conn, server, mob, hand, stack)
    if not mob.tame and food:
        await _consume(conn, server, hand)
        await _eating_sound(server, mob)
        wolf.try_to_tame(mob, conn, server)
        mob.persistent = True
        await _swing(conn, server, hand)
        return True
    owned = mob.tame and wolf.is_owner(mob, conn)
    color = dye_color(item) if owned and stack is not None else None
    if color is not None and color != mob.collar:
        mob.collar = color
        await _consume(conn, server, hand)
    elif owned and food and mob.health < mob.max_health:
        await _consume(conn, server, hand)
        await _eating_sound(server, mob)
        mob.set_health(mob.health + (food_of(item) or {}).get("nutrition", 1.0))
    elif stack is not None and await _use(conn, server, mob, hand, stack):
        return True
    elif owned:
        wolf.toggle_sitting(mob)
        return True
    else:
        return False
    mob.persistent = True
    await _swing(conn, server, hand)
    return True


async def _use_on_parrot(conn, server, mob, hand: int, stack) -> bool:
    """Parrot.mobInteract"""
    from world import parrot, wolf
    item = stack.item_id if stack is not None else ""
    if not mob.tame and item in animals.item_tag("parrot_food"):
        await _consume(conn, server, hand)
        await animals.play_sound(server, mob, "entity.parrot.eat", 1.0, parrot.voice())
        parrot.try_to_tame(mob, conn, server)
    elif item == parrot.COOKIE:
        from handlers.play.combat import _broadcast_entity_hurt, damage_mob
        await _consume(conn, server, hand)
        if not mob.invulnerable or conn.gamemode == "creative":
            mob.invulnerable_ticks = 0
            killed = damage_mob(server, mob, 3.4e38, source=conn, damage_type="minecraft:player_attack")
            await _broadcast_entity_hurt(server, mob.entity_id, mob.x, mob.z, attacker=conn,
                                         damage_type="minecraft:player_attack", dead=killed)
    elif mob.tame and mob.on_ground and wolf.is_owner(mob, conn):
        mob.sitting = not mob.sitting
        return True
    else:
        return False
    await _swing(conn, server, hand)
    return True


async def _use_on_panda(conn, server, mob, hand: int, stack) -> bool:
    """Panda.mobInteract"""
    from world import panda
    from world.inventory import ItemStack
    item = stack.item_id if stack is not None else ""
    if item.endswith("_spawn_egg"):
        return await _spawn_child(conn, server, mob, hand, stack)
    if panda.scared(mob, server):
        return False
    if mob.panda.on_back:
        mob.panda.on_back = False
        return True
    if not animals.is_food(mob, item):
        return False
    if mob.prey is not None:
        mob.panda.got_bamboo = True
    if mob.age < 0:
        animals.age_up(mob, animals.feeding_seconds(mob.age), True)
    elif mob.age == 0 and mob.in_love <= 0:
        animals.fall_in_love(mob, conn, server)
    elif mob.panda.sitting or mob.in_water:
        return False
    else:
        panda.feed(mob, ItemStack(item, 1), server, conn.gamemode != "creative")
    await _consume(conn, server, hand)
    await _swing(conn, server, hand)
    return True


async def _use_on_horse(conn, server, mob, hand: int, stack) -> bool:
    """Horse.mobInteract, AbstractChestedHorse.mobInteract and AbstractHorse.mobInteract"""
    from world import horse, riding
    from world.inventory import ItemStack
    item = stack.item_id if stack is not None else ""
    opens = mob.age >= 0 and mob.tame and getattr(conn, "sneaking", False)
    if item.endswith("_spawn_egg"):
        return await _use(conn, server, mob, hand, stack)
    if mob.passenger is None and not opens and stack is not None:
        if animals.is_food(mob, item):
            if not horse.eat(mob, item, conn, server):
                return False
            await _consume(conn, server, hand)
            await _swing(conn, server, hand)
            return True
        if not mob.tame:
            horse.make_mad(mob, server)
            return True
        if mob.mob_type in horse.CHESTED and item == "minecraft:chest" and not horse.chested(mob):
            horse.set_chest(mob, True)
            await animals.play_sound(server, mob, f"entity.{horse.voice_of(mob)}.chest", 1.0,
                                     (_rng.random() - _rng.random()) * 0.2 + 1.0)
            await _consume(conn, server, hand)
            return True
    if mob.passenger is not None or mob.age < 0:
        return stack is not None and await _use(conn, server, mob, hand, stack)
    if opens:
        return await riding.open_menu(conn, server, mob)
    for slot in (horse.SADDLE, horse.ARMOR) if mob.tame and stack is not None else ():
        if horse.may_place(mob.saddlebags, slot, item) and horse.stack_in(mob, slot) is None:
            mob.saddlebags.items[slot] = ItemStack(item, 1, stack.damage, dict(stack.nbt or {}))
            await _consume(conn, server, hand)
            return True
    return await riding.get_on(mob, conn, server)


async def _swing(conn, server, hand: int) -> None:
    """The client cannot tell that feeding worked, so the server moves the arm (InteractionResult.SUCCESS)."""
    from protocol.data_types import write_ubyte, write_varint
    from protocol.packet_map import get_clientbound_packet
    for player in server.get_online_players():
        if player is conn or conn.entity_id in player.tracked_players:
            pid = get_clientbound_packet(player.protocol_version, "animation")
            if pid is not None:
                await player.send_packet(pid, write_varint(conn.entity_id) + write_ubyte(3 if hand == 1 else 0))


async def _milk(conn, server, mob, hand: int) -> bool:
    from world.goat import sound as goat_sound
    from world.buckets import _exchange
    from world.inventory import ItemStack
    sound = "entity.cow.milk" if mob.goat is None else goat_sound(mob, "milk")
    await animals.play_sound(server, mob, sound, 1.0, 1.0, SOUND_PLAYERS, exclude=conn)
    await _exchange(conn, server, hand, ItemStack("minecraft:milk_bucket", 1))
    return True


async def _eating_sound(server, mob) -> None:
    """Goat.mobInteract, Fox.usePlayerItem; most animals eat silently"""
    if mob.goat is not None:
        from world.goat import sound
        await animals.play_sound(server, mob, sound(mob, "eat"), 1.0, _rng.uniform(0.8, 1.2))
    elif mob.fox is not None:
        await animals.play_sound(server, mob, "entity.fox.eat")
    elif mob.mob_type == "cat":
        await animals.play_sound(server, mob, "entity.cat.eat")


async def _shear(conn, server, mob, hand: int, stack) -> bool:
    if mob.sheared or mob.age < 0:
        return False
    from handlers.play.entities import broadcast_entity_spawn
    from world.vibrations import post
    await animals.play_sound(server, mob, "entity.sheep.shear", 1.0, 1.0, SOUND_PLAYERS)
    mob.sheared = True
    for _ in range(1 + _rng.randrange(3)):
        item = server.entity_manager.create_item(mob.x, mob.y + 1.0, mob.z, f"minecraft:{mob.color}_wool", 1)
        item.pickup_delay = 10
        item.vx = (_rng.random() - _rng.random()) * 0.1
        item.vy = _rng.random() * 0.05
        item.vz = (_rng.random() - _rng.random()) * 0.1
        await broadcast_entity_spawn(server, item)
    post(server, "shear", (mob.x, mob.y, mob.z), conn)
    await _wear_shears(conn, server, hand, stack)
    return True


async def _wear_shears(conn, server, hand: int, stack) -> None:
    from handlers.play.item_use import _sync_inventory
    from world.buckets import held_slot
    from world.item_properties import damage_held_item, damage_item
    if conn.gamemode != "creative":
        if hand == 0:
            await damage_held_item(conn, server)
        else:
            if damage_item(stack, 1):
                conn.inventory_obj.set_slot(held_slot(conn, hand), None)
            await _sync_inventory(conn, server)


async def _fill_bowl(conn, server, mob, hand: int) -> bool:
    from world.buckets import _exchange
    from world.mooshroom import milk
    sound = "milk" if mob.stew is None else "suspicious_milk"
    await _exchange(conn, server, hand, milk(mob), once=False)
    await animals.play_sound(server, mob, f"entity.mooshroom.{sound}", 1.0, 1.0)
    return True


async def _shear_mooshroom(conn, server, mob, hand: int, stack) -> bool:
    from handlers.play.entities import broadcast_entity_spawn
    from world.mooshroom import shear
    from world.vibrations import post
    await animals.play_sound(server, mob, "entity.mooshroom.shear", 1.0, 1.0, SOUND_PLAYERS)
    await _send_explosion(server, mob.x, mob.y + float(mob.profile["height"]) / 2, mob.z)
    for entity in shear(mob, server):
        await broadcast_entity_spawn(server, entity)
    post(server, "shear", (mob.x, mob.y, mob.z), conn)
    await _wear_shears(conn, server, hand, stack)
    return True


async def _send_explosion(server, x: float, y: float, z: float) -> None:
    """ServerLevel.sendParticles with one explosion particle"""
    from protocol.data_types import write_boolean, write_double, write_float, write_int, write_varint
    from protocol.packet_map import get_clientbound_packet
    from world.explosion import EXPLOSION_PARTICLE
    from world.vibrations import PARTICLE_RANGE
    payload = (write_boolean(False) + b"".join(write_double(v) for v in (x, y, z)) + write_float(0.0) * 4
               + write_int(1) + write_varint(EXPLOSION_PARTICLE))
    for player in server.get_online_players():
        near = (player.x - x) ** 2 + (player.y - y) ** 2 + (player.z - z) ** 2 < PARTICLE_RANGE ** 2
        pid = get_clientbound_packet(player.protocol_version, "particle") if player.protocol_version == 767 else None
        if near and pid is not None:
            await player.send_packet(pid, payload)


async def _dye(conn, server, mob, hand: int, stack) -> bool:
    """DyeItem.interactLivingEntity"""
    from world.workstations import dye_color
    color = dye_color(stack.item_id)
    if color is None or mob.sheared or mob.color == color:
        return False
    await animals.play_sound(server, mob, "item.dye.use", 1.0, 1.0, SOUND_PLAYERS, exclude=conn)
    mob.color = color
    await _consume(conn, server, hand)
    return True


# ---------------------------------------------------------------- spawn eggs

def _egg_type(item_id: str) -> str | None:
    """The mob of a spawn egg, or None when PyMC does not have that mob."""
    from world.entities import MOB_PROFILES
    name = item_id.split(":")[-1]
    kind = name[:-len("_spawn_egg")] if name.endswith("_spawn_egg") else None
    return kind if kind in MOB_PROFILES else None


async def _spawn_child(conn, server, mob, hand: int, stack) -> bool:
    """SpawnEggItem.spawnOffspringFromSpawnEgg"""
    from world.monsters import ZOMBIES, set_baby
    zombie = mob.mob_type in ZOMBIES
    if (mob.animal is None and not zombie) or _egg_type(stack.item_id) != mob.mob_type:
        return False
    from handlers.play.entities import broadcast_entity_spawn
    if zombie:
        child = server.entity_manager.create_mob(mob.x, mob.y, mob.z, mob.mob_type)
        set_baby(child, True)
    else:
        child = animals.offspring(mob, mob, server)
        if child.fox is not None:
            from world import fox, wolf
            fox.trust(child, wolf._uuid(conn))
        server.entity_manager.add_entity(child)
    await broadcast_entity_spawn(server, child)
    await _consume(conn, server, hand)
    return True


async def use_spawn_egg(conn, server, hand: int, pos, face: int, state: int) -> bool:
    """SpawnEggItem.useOn. True: the item is a spawn egg, the click is used up."""
    stack = _held(conn, hand)
    if stack is None or not stack.item_id.endswith("_spawn_egg"):
        return False
    from world.buckets import _beside, _may_interact
    kind = _egg_type(stack.item_id)
    if kind is None or not _may_interact(conn, server, pos):
        return True
    from handlers.play.entities import broadcast_entity_spawn
    from world.entities import _is_passable
    from world.spawning import finalize_spawn
    from world.vibrations import post
    x, y, z = pos if _is_passable(state) else _beside(pos, face)
    mob = server.entity_manager.create_mob(x + 0.5, float(y), z + 0.5, kind)
    mob.yaw = _rng.random() * 360.0 - 180.0
    finalize_spawn(mob, _rng, server=server)
    await broadcast_entity_spawn(server, mob)
    await _consume(conn, server, hand)
    post(server, "entity_place", tuple(v + 0.5 for v in pos), conn)
    return True
