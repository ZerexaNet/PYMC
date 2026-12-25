"""
Beacons (block audit 1e-3): BeaconBlock.useWithoutItem opens the BeaconMenu, the Set Beacon
packet picks the powers for a payment item (BeaconMenu.updateEffects), and every 80 ticks
BeaconBlockEntity.tick checks the beam and the pyramid and gives the powers to players in
range (BeaconBlockEntity.applyEffects). The beacon's data is a "beacon" ContainerData:
items[0] is the payment slot, extra holds the levels and the powers.
"""

from __future__ import annotations

# BeaconBlockEntity.BEACON_EFFECTS by tier; any of them is accepted (BeaconBlockEntity.filterEffect)
BEACON_EFFECTS = (("speed", "haste"), ("resistance", "jump_boost"), ("strength",), ("regeneration",))
VALID_EFFECTS = {effect for tier in BEACON_EFFECTS for effect in tier}

_PAYMENT: set | None = None
_BASE: set | None = None


def is_payment(item_id: str) -> bool:
    """ItemTags.BEACON_PAYMENT_ITEMS."""
    global _PAYMENT
    if _PAYMENT is None:
        from protocol.gamedata import load_data
        from .inventory import protocol_id_to_item_name
        _PAYMENT = {protocol_id_to_item_name(i)
                    for i in load_data("tags_767.json")["minecraft:item"]["minecraft:beacon_payment_items"]}
    return item_id in _PAYMENT


def _base_blocks() -> set:
    """BlockTags.BEACON_BASE_BLOCKS as block names."""
    global _BASE
    if _BASE is None:
        import json
        from protocol.gamedata import load_data
        from .chunk_io import _find_blocks_json
        with open(_find_blocks_json(), "r", encoding="utf-8") as f:
            by_id = {block["id"]: "minecraft:" + block["name"] for block in json.load(f)}
        _BASE = {by_id[i] for i in load_data("tags_767.json")["minecraft:block"]["minecraft:beacon_base_blocks"]}
    return _BASE


def _effect_data(effect: str | None) -> int:
    """BeaconMenu.encodeEffect: registry id + 1, 0 for none."""
    from .effects import effect_id
    return 0 if effect is None else (effect_id(effect) or 0) + 1


def properties(beacon) -> dict:
    """The menu's ContainerData: 0 levels, 1 primary, 2 secondary."""
    return {0: int(beacon.extra.get("levels", 0)), 1: _effect_data(beacon.extra.get("primary")),
            2: _effect_data(beacon.extra.get("secondary"))}


# ---------------------------------------------------------------- the menu

class BeaconBehavior:
    """BeaconBlock.useWithoutItem: BeaconMenu (payment slot, then the player's 36)."""

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        from .block_behavior import container_manager
        from .block_entities import ensure_kind
        from .enchanting_window import send_properties
        from .inventory import send_container_content, send_open_container
        if conn.gamemode == "spectator":
            return True
        beacon = ensure_kind(x, y, z, "beacon")
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = "block"
        await send_open_container(conn, window_id, "minecraft:beacon", {"translate": "container.beacon"})
        slots = list(beacon.items)
        inv = conn.inventory_obj
        slots.extend(inv.get_slot(i) for i in range(9, 36))
        slots.extend(inv.get_slot(i) for i in range(9))
        await send_container_content(conn, window_id, slots)
        await send_properties(conn, window_id, properties(beacon))
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True

    @staticmethod
    async def on_place(conn, server, x, y, z, face) -> bool:
        return True

    @staticmethod
    async def on_step_on(conn, server, x, y, z) -> None:
        return


def _open_beacon(conn):
    from .block_behavior import container_manager
    pos = getattr(conn, "_open_container_pos", None)
    if pos is None or getattr(conn, "_open_window_id", None) is None:
        return None, None
    beacon = container_manager.get_container(*pos)
    return (beacon, pos) if beacon is not None and beacon.type == "beacon" else (None, None)


async def handle_set_beacon(conn, payload: bytes, server) -> None:
    """ServerGamePacketListenerImpl.handleSetBeaconPacket -> BeaconMenu.updateEffects."""
    from protocol.data_types import read_boolean, read_varint
    from .effects import EFFECTS
    from .enchanting_window import send_properties
    from .inventory_interactions import _sync_open_container
    offset = 0
    chosen = []
    for _ in range(2):
        present, offset = read_boolean(payload, offset)
        effect = None
        if present:
            registry_id, offset = read_varint(payload, offset)
            effect = EFFECTS[registry_id] if 0 <= registry_id < len(EFFECTS) else None
        chosen.append(effect if effect in VALID_EFFECTS else None)
    beacon, pos = _open_beacon(conn)
    if beacon is None:
        return
    payment = beacon.items[0]
    if payment is None or payment.is_empty:
        return
    primary, secondary = chosen
    if beacon.extra.get("beam") and server is not None and hasattr(server, "play_sound"):
        await server.play_sound(pos, "minecraft:block.beacon.power_select", 1.0, 1.0, 4)
    beacon.extra["primary"] = primary
    beacon.extra["secondary"] = secondary
    payment.count -= 1
    if payment.count <= 0:
        beacon.items[0] = None
    await send_properties(conn, conn._open_window_id, properties(beacon))
    await _sync_open_container(conn, conn._open_window_id)


def return_payment(conn) -> list:
    """BeaconMenu.removed: the payment item goes back to the player (the caller drops what does not fit)."""
    beacon, _ = _open_beacon(conn)
    if beacon is None:
        return []
    stack = beacon.items[0]
    beacon.items[0] = None
    if stack is None or stack.is_empty:
        return []
    left = conn.inventory_obj.add_item(stack) if conn.inventory_obj is not None else stack.count
    if left <= 0:
        return []
    extra = stack.copy()
    extra.count = left
    return [extra]


# ---------------------------------------------------------------- ticking

def beam_clear(server, x: int, y: int, z: int) -> bool:
    """BeaconBlockEntity.tick's beam check: no block above with light block 15 (bedrock lets it through)."""
    from .editing import get_world_block
    from .chunk_io import STATE_ID_TO_BLOCK
    from .lighting import _light_tables
    opacity = _light_tables()[0]
    for by in range(y + 1, 320):
        state = get_world_block(server, x, by, z)
        if state is None:
            return False
        if state < len(opacity) and opacity[state] >= 15 \
                and STATE_ID_TO_BLOCK.get(state, ("",))[0] != "minecraft:bedrock":
            return False
    return True


def pyramid_levels(server, x: int, y: int, z: int) -> int:
    """BeaconBlockEntity.updateBase: complete layers of beacon base blocks below, up to 4."""
    from .editing import get_world_block
    from .chunk_io import STATE_ID_TO_BLOCK
    base = _base_blocks()
    levels = 0
    for layer in range(1, 5):
        ly = y - layer
        if ly < -64:
            break
        for bx in range(x - layer, x + layer + 1):
            for bz in range(z - layer, z + layer + 1):
                if STATE_ID_TO_BLOCK.get(get_world_block(server, bx, ly, bz) or 0, ("",))[0] not in base:
                    return levels
        levels = layer
    return levels


async def tick_beacon(server, pos, beacon) -> None:
    """The every-80-ticks part of BeaconBlockEntity.tick (and applyEffects / playSound)."""
    from handlers.play.effects import apply_effects
    from .effects import EffectInstance
    x, y, z = pos
    was_active = int(beacon.extra.get("levels", 0)) > 0
    beam = beam_clear(server, x, y, z)
    beacon.extra["beam"] = beam
    if beam:
        beacon.extra["levels"] = pyramid_levels(server, x, y, z)
    levels = int(beacon.extra.get("levels", 0))
    active = beam and levels > 0
    if active and not was_active:
        from .advancement_triggers import fire
        for player in server.get_online_players():
            # AABB(x, y, z, x, y - 4, z).inflate(10, 5, 10)
            if abs(player.x - x) <= 10 and abs(player.z - z) <= 10 and y - 9 <= player.y <= y + 5:
                fire(player, "construct_beacon", server, level=levels)
    play = getattr(server, "play_sound", None)
    if active:
        primary, secondary = beacon.extra.get("primary"), beacon.extra.get("secondary")
        if primary is not None:
            reach = levels * 10 + 10
            amplifier = 1 if levels >= 4 and primary == secondary else 0
            duration = (9 + levels * 2) * 20
            for player in server.get_online_players():
                # AABB(pos).inflate(reach).expandTowards(0, level height, 0)
                if not (x - reach <= player.x <= x + 1 + reach and z - reach <= player.z <= z + 1 + reach
                        and y - reach <= player.y <= y + 1 + reach + 384):
                    continue
                effects = [EffectInstance(primary, amplifier, duration, ambient=True, show_particles=True)]
                if levels >= 4 and secondary is not None and secondary != primary:
                    effects.append(EffectInstance(secondary, 0, duration, ambient=True, show_particles=True))
                await apply_effects(player, effects)
        if play is not None:
            await play(pos, "minecraft:block.beacon.ambient", 1.0, 1.0, 4)
    if play is not None and beam:
        if active and not was_active:
            await play(pos, "minecraft:block.beacon.activate", 1.0, 1.0, 4)
        elif was_active and levels == 0:
            await play(pos, "minecraft:block.beacon.deactivate", 1.0, 1.0, 4)
