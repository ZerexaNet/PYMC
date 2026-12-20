"""
全方块可用性审计 (block usability audit).

Runs every block of world/blocks.json through the real play handlers
(handlers.play.blocks._use_item_on / _handle_block_dig) in an in-memory
world: place it like a player, break it in survival with the best tool,
right click it (with the item vanilla needs), and compare with vanilla data.

    python tools/block_audit.py                 # quick audit, summary
    python tools/block_audit.py --full          # + orientation sweep (slow)
    python tools/block_audit.py --json out.json --markdown out.md

Issue codes (one block can have several):
    H0  vanilla hardness 0 (instant break) but the server treats it as harder
    H-  vanilla unbreakable (-1) but the server lets players break it
    H   other hardness mismatch with vanilla
    P   placing the block's item does not produce the block
    S   (--full) facing/rotation/... does not follow the placement context
    S2  second half of a two-block plant/door/bed not placed
    C   fence/pane/wall/bars does not connect to a neighbour when placed
    V   plant placed on bare stone (vanilla canSurvive rejects it)
    D   block cannot be broken
    D2  breaking one half leaves the other half
    L   vanilla drops something, the server drops nothing
    LX  the server drops an item that does not exist
    F   right click does nothing (vanilla does something)

tests/test_block_audit.py keeps every count at or below
tests/data/block_audit_baseline.json.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import struct
import sys
from collections import Counter, defaultdict
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ISSUE_CODES = ("H0", "H-", "H", "P", "S", "S2", "C", "V", "D", "D2", "L", "LX", "F")

# --------------------------------------------------------------------------
# vanilla knowledge used by the audit
# --------------------------------------------------------------------------

# floor item -> wall variant (vanilla StandingAndWallBlockItem)
_WALL_SUFFIXES = (("_wall_hanging_sign", "_hanging_sign"), ("_wall_sign", "_sign"), ("_wall_banner", "_banner"),
                  ("_wall_head", "_head"), ("_wall_skull", "_skull"), ("_coral_wall_fan", "_coral_fan"))
_WALL_TORCHES = {"wall_torch": "torch", "soul_wall_torch": "soul_torch", "redstone_wall_torch": "redstone_torch"}
# created by buckets, flint and steel, or by using an item on another block: not placed directly
_SPECIAL_ITEMS = {
    "water": "water_bucket", "lava": "lava_bucket", "powder_snow": "powder_snow_bucket", "bamboo_sapling": "bamboo",
    "fire": "flint_and_steel", "soul_fire": "flint_and_steel", "nether_portal": "flint_and_steel",
    "water_cauldron": "water_bucket", "lava_cauldron": "lava_bucket", "powder_snow_cauldron": "powder_snow_bucket",
}
# placed against a wall / under a ceiling only
_WALL_ONLY = {"ladder", "tripwire_hook", "cocoa", "vine", "glow_lichen"}
_CEILING_ONLY = {"hanging_roots", "spore_blossom", "cave_vines", "weeping_vines", "pointed_dripstone"}
TALL_PLANTS = ("tall_grass", "large_fern", "sunflower", "lilac", "rose_bush", "peony", "pitcher_plant",
               "tall_seagrass", "small_dripleaf")

# right click does something in vanilla (survival)
_INTERACTIVE = {
    "chest", "trapped_chest", "barrel", "hopper", "dispenser", "dropper", "furnace", "blast_furnace",
    "smoker", "brewing_stand", "crafter", "ender_chest", "crafting_table", "stonecutter", "loom",
    "cartography_table", "smithing_table", "grindstone", "enchanting_table", "anvil", "chipped_anvil",
    "damaged_anvil", "lectern", "beacon", "lever", "repeater", "comparator", "note_block", "jukebox",
    "daylight_detector", "cake", "composter", "respawn_anchor", "bell", "flower_pot", "chiseled_bookshelf",
    "decorated_pot", "dragon_egg", "command_block", "chain_command_block", "repeating_command_block",
    "structure_block", "jigsaw", "redstone_wire", "redstone_ore", "deepslate_redstone_ore",
    "cauldron", "water_cauldron", "lava_cauldron", "powder_snow_cauldron", "vault", "lodestone",
    "end_portal_frame", "sweet_berry_bush", "cave_vines", "cave_vines_plant", "pumpkin", "beehive",
    "bee_nest", "campfire", "soul_campfire", "tnt",
}
_INTERACTIVE_SUFFIXES = ("_door", "_trapdoor", "_fence_gate", "_button", "_bed", "_sign", "_hanging_sign",
                         "shulker_box", "candle_cake")
# the item a player uses on the block, and the state that makes the use do something
_PROBE_ITEM = {
    "tnt": "flint_and_steel", "pumpkin": "shears", "cauldron": "water_bucket", "water_cauldron": "bucket",
    "lava_cauldron": "bucket", "powder_snow_cauldron": "bucket", "end_portal_frame": "ender_eye",
    "lodestone": "compass", "composter": "wheat_seeds", "respawn_anchor": "glowstone", "campfire": "beef",
    "soul_campfire": "beef", "jukebox": "music_disc_13", "bee_nest": "shears", "beehive": "shears",
    "chiseled_bookshelf": "book", "flower_pot": "poppy", "vault": "trial_key", "lectern": "writable_book",
}
_PROBE_PROPS = {"sweet_berry_bush": {"age": "3"}, "cave_vines": {"berries": "true"},
                "cave_vines_plant": {"berries": "true"}, "bee_nest": {"honey_level": "5"},
                "beehive": {"honey_level": "5"}, "water_cauldron": {"level": "3"},
                "powder_snow_cauldron": {"level": "3"}}
# (face, cursor) for blocks that only react to some sides (BellBlock.isProperHit)
_PROBE_HIT = {"bell": (2, (0.5, 0.5, 0.0)), "chiseled_bookshelf": (2, (0.5, 0.5, 0.0))}
_OPERATOR_ONLY = ("command_block", "structure_block", "jigsaw")

# support blocks for plants (vanilla mayPlaceOn)
_ON_FARMLAND = {"wheat", "carrots", "potatoes", "beetroots", "melon_stem", "pumpkin_stem", "torchflower_crop",
                "pitcher_crop"}
_ON_NYLIUM = {"crimson_fungus", "warped_fungus", "crimson_roots", "warped_roots", "nether_sprouts", "twisting_vines"}
_ON_DIRT_KEYS = ("sapling", "_tulip", "orchid", "daisy", "allium", "bluet", "poppy", "dandelion", "cornflower",
                 "lily_of_the_valley", "wither_rose", "fern", "short_grass", "tall_grass", "dead_bush", "sunflower",
                 "lilac", "rose_bush", "peony", "propagule", "sweet_berry", "torchflower", "pitcher_plant",
                 "big_dripleaf", "small_dripleaf")
_ON_DIRT = {"bamboo", "azalea", "flowering_azalea", "pink_petals"}

# vanilla allows these on bare stone: vines need a sturdy face, mushrooms only darkness (not modelled here)
_STONE_OK = {"twisting_vines", "weeping_vines", "brown_mushroom", "red_mushroom"}
# placed with Use Item (ray to a water source), not Use Item On
_ON_WATER = {"lily_pad", "frogspawn"}

_CONNECTING_SUFFIXES = ("_fence", "_wall", "_pane")
_CONNECTING = {"glass_pane", "iron_bars"}

_CATEGORIES = (
    ("流体/空气/技术方块", lambda s: s in ("air", "cave_air", "void_air", "water", "lava", "bubble_column", "light",
                                    "barrier", "structure_void", "moving_piston", "piston_head", "end_portal",
                                    "end_gateway", "nether_portal", "fire", "soul_fire", "frosted_ice")),
    ("命令/结构/测试", lambda s: "command_block" in s or s in ("structure_block", "jigsaw", "trial_spawner",
                                                            "vault", "spawner")),
    ("容器", lambda s: s in ("chest", "trapped_chest", "barrel", "hopper", "dispenser", "dropper", "ender_chest",
                             "crafter") or s.endswith("shulker_box")),
    ("熔炉/酿造", lambda s: s in ("furnace", "blast_furnace", "smoker", "brewing_stand", "campfire", "soul_campfire")),
    ("工作站", lambda s: s in ("crafting_table", "stonecutter", "loom", "cartography_table", "smithing_table",
                              "grindstone", "enchanting_table", "anvil", "chipped_anvil", "damaged_anvil",
                              "lectern", "beacon", "fletching_table", "composter", "cauldron", "water_cauldron",
                              "lava_cauldron", "powder_snow_cauldron", "bell", "respawn_anchor", "lodestone",
                              "chiseled_bookshelf", "decorated_pot", "jukebox", "note_block", "conduit")),
    ("红石元件", lambda s: s in ("redstone_wire", "redstone_torch", "redstone_wall_torch", "repeater", "comparator",
                                "observer", "piston", "sticky_piston", "lever", "redstone_lamp", "daylight_detector",
                                "target", "tripwire", "tripwire_hook", "tnt", "redstone_block", "sculk_sensor",
                                "calibrated_sculk_sensor")
                  or s.endswith(("_button", "pressure_plate", "rail"))),
    ("门/活板门/栅栏门", lambda s: s.endswith(("_door", "_trapdoor", "_fence_gate"))),
    ("床", lambda s: s.endswith("_bed")),
    ("告示牌/旗帜/头颅", lambda s: s.endswith(("sign", "_head", "_skull")) or "banner" in s),
    ("盆栽", lambda s: s.startswith("potted_") or s == "flower_pot"),
    ("蜡烛/蛋糕", lambda s: "candle" in s or s == "cake"),
    ("台阶/楼梯", lambda s: s.endswith(("_slab", "_stairs"))),
    ("栅栏/墙/玻璃板/铁栏", lambda s: s.endswith(("_fence", "_wall", "pane")) or s in ("iron_bars", "chain")),
    ("原木/木头", lambda s: s.endswith(("_log", "_wood", "_hyphae")) or (s.endswith("_stem") and "melon" not in s
                                                                     and "pumpkin" not in s)
                          or s.startswith(("bamboo_block", "stripped_bamboo"))),
    ("树叶", lambda s: s.endswith("_leaves")),
    ("作物/植物", lambda s: any(k in s for k in (
        "sapling", "flower", "tulip", "orchid", "daisy", "allium", "bluet", "poppy", "dandelion", "cornflower",
        "lily", "rose", "fern", "grass", "bush", "wheat", "carrots", "potatoes", "beetroots", "stem", "wart",
        "cactus", "sugar_cane", "kelp", "seagrass", "vine", "mushroom", "fungus", "roots", "sprouts", "bamboo",
        "azalea", "dripleaf", "propagule", "petals", "lilac", "peony", "sunflower", "cocoa", "chorus", "pitcher",
        "torchflower", "spore", "lichen", "moss", "pickle", "berry"))),
    ("珊瑚", lambda s: "coral" in s),
    ("矿石/矿物块", lambda s: s.endswith("_ore") or s.startswith("raw_") or "amethyst" in s or "copper" in s
                             or s in ("coal_block", "iron_block", "gold_block", "diamond_block", "emerald_block",
                                      "lapis_block", "netherite_block", "redstone_block", "ancient_debris")),
)


def category(short: str) -> str:
    for name, matches in _CATEGORIES:
        if matches(short):
            return name
    return "其他"


def is_interactive(short: str) -> bool:
    if short in _INTERACTIVE or short.startswith("potted_"):
        return True
    return short.endswith(_INTERACTIVE_SUFFIXES) and short not in ("iron_door", "iron_trapdoor")


# --------------------------------------------------------------------------
# in-memory world
# --------------------------------------------------------------------------

class _Storage:
    def __init__(self, stone):
        self.chunks = {}
        self.world_dir = "/nonexistent"
        self._stone = stone

    def load_generated_chunk(self, cx, cz):
        chunk = self.chunks.get((cx, cz))
        if chunk is None:
            chunk = [[[0] * 16 for _ in range(16)] for _ in range(384)]
            for z in range(16):
                for x in range(16):
                    chunk[63 + 64][z][x] = self._stone
            self.chunks[(cx, cz)] = chunk
        return chunk

    def save_generated_chunk(self, cx, cz, chunk, biomes=None):
        self.chunks[(cx, cz)] = chunk

    def __getattr__(self, item):        # any other storage call is a no-op here
        return lambda *a, **k: None


class _Conn(SimpleNamespace):
    async def send_packet(self, packet_id, payload=b""):
        self.sent.append(packet_id)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


async def _noop(*args, **kwargs):
    return None


class Auditor:
    def __init__(self, full: bool = False, native: bool = False):
        from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE, STATE_ID_TO_BLOCK
        from world.chunk_io import _find_blocks_json
        self.full = full
        self.native = native        # C++ redstone engine instead of the Python reference
        self.default = BLOCK_NAME_TO_DEFAULT_STATE
        self.blocks_of = STATE_ID_TO_BLOCK
        with open(_find_blocks_json(), "r", encoding="utf-8") as f:
            self.vanilla = json.load(f)
        with open(os.path.join(ROOT, "protocol", "data", "items_767.json"), "r", encoding="utf-8") as f:
            names = json.load(f)["names"]
        self.items = {"minecraft:" + n for n in names}
        self.item_by_id = {i: "minecraft:" + n for i, n in enumerate(names)}
        self.stone = self.S("stone")
        self.capture = _Capture()
        self.loop = None

    # ------------------------------------------------------------ helpers
    def S(self, name, **props):
        from world.placement import with_props
        state = self.default["minecraft:" + name]
        return with_props(state, **props) if props else state

    def name_of(self, state):
        return self.blocks_of.get(state, ("?", {}))[0]

    def props_of(self, state):
        return self.blocks_of.get(state, ("?", {}))[1]

    def run(self, coro):
        return self.loop.run_until_complete(coro)

    def world(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        from world.rs import RedstoneEngine
        storage = _Storage(self.stone)
        entities = []
        next_id = [1000]

        def new_id():
            next_id[0] += 1
            return next_id[0]

        def create_item(x, y, z, item_name="minecraft:stone", count=1, *a, stack=None, **k):
            item = SimpleNamespace(kind="item", entity_id=new_id(), x=x, y=y, z=z, vx=0, vy=0, vz=0,
                                   item_name=item_name, count=count, alive=True, metadata={},
                                   stack=stack.copy() if stack is not None else None)
            entities.append(item)
            return item

        manager = SimpleNamespace(create_item=create_item, list_entities=lambda: entities,
                                  get_entity=lambda i: None, add_entity=entities.append,
                                  of_kind=lambda k: [], tick_stamp=0, create_tnt=lambda *a, **k: None)
        server = SimpleNamespace(world_storage=storage, entity_manager=manager, get_online_players=lambda: [],
                                 get_next_entity_id=new_id, redstone_engine=None, fluid_system=None,
                                 players={}, connections=[], plugin_manager=None, mod_manager=None,
                                 block_actions=[])

        async def send_block_action(pos, block, event_id, param):
            server.block_actions.append((tuple(pos), block, event_id, param))

        server._send_block_action = send_block_action
        server.get_block_at = lambda x, y, z: hb._get_block_at(server, x, y, z)
        if self.native:
            from world.rs.native import NativeRedstoneEngine
            server.redstone_engine = NativeRedstoneEngine(server)
        else:
            server.redstone_engine = RedstoneEngine(server)
        container_manager.block_reader = server.get_block_at
        return server, entities

    def conn(self, item=None, yaw=0.0, pitch=30.0, gamemode="survival", pos=(0.5, 64.0, -4.5)):
        from world.inventory import ItemStack, PlayerInventory
        inventory = PlayerInventory()
        if item:
            inventory.set_slot(0, ItemStack(item, 64))
        return _Conn(sent=[], gamemode=gamemode, yaw=yaw, pitch=pitch, x=pos[0], y=pos[1], z=pos[2],
                     sneaking=False, selected_hotbar_slot=0, inventory_obj=inventory, entity_id=1,
                     protocol_version=767, version_handler=None, username="audit",
                     uuid="00000000-0000-0000-0000-000000000001", inventory_state_id=0,
                     food=10, saturation=0.0, health=20.0)

    @staticmethod
    def get(server, x, y, z):
        import handlers.play.blocks as hb
        return hb._get_block_at(server, x, y, z)

    @staticmethod
    def put(server, x, y, z, state):
        chunk = server.world_storage.load_generated_chunk(x >> 4, z >> 4)
        chunk[y + 64][z & 15][x & 15] = state

    def place(self, item, support=None, face=1, yaw=0.0, pitch=30.0, target=(0, 63, 0), env=None,
              cursor=(0.5, 1.0, 0.5)):
        import handlers.play.blocks as hb
        server, _ = self.world()
        if support is not None:
            self.put(server, *target, support)
        for pos, state in (env or {}).items():
            self.put(server, *pos, state)
        conn = self.conn(item, yaw=yaw, pitch=pitch)
        del self.capture.messages[:]
        self.run(hb._use_item_on(conn, server, 0, *target, face, cursor))
        dx, dy, dz = hb.FACE_OFFSETS[face]
        pos = (target[0] + dx, target[1] + dy, target[2] + dz)
        return server, pos, self.get(server, *pos)

    def place_on_water(self, item):
        """Use Item while looking down at a water source at (0, 63, 0)."""
        from handlers.play.effects import handle_use_item
        server, _ = self.world()
        self.put(server, 0, 63, 0, self.S("water"))
        conn = self.conn(item, yaw=0.0, pitch=46.0, pos=(0.5, 64.0, -1.5))
        del self.capture.messages[:]
        self.run(handle_use_item(conn, b"", server))
        return server, (0, 64, 0), self.get(server, 0, 64, 0)

    def dig(self, server, pos, tool, gamemode="survival"):
        import handlers.play.blocks as hb
        x, y, z = pos
        conn = self.conn(tool, gamemode=gamemode, pos=(x + 0.5, y, z - 2.5))
        packed = ((x & 0x3FFFFFF) << 38) | ((z & 0x3FFFFFF) << 12) | (y & 0xFFF)
        status = 0 if gamemode == "creative" else 2
        self.run(hb._handle_block_dig(conn, bytes([status]) + struct.pack(">q", packed) + bytes([1, 1]), server))
        pending = asyncio.all_tasks(self.loop)       # the drops are spawned by a task
        if pending:
            self.run(asyncio.gather(*pending))
        # network/server.py turns the engine's drop effects into items
        from world.block_behavior import get_block_drops
        for kind, payload in server.redstone_engine.drain_pending_effects():
            if kind == "drop":
                name, props = self.blocks_of.get(payload["state"], ("minecraft:air", {}))
                for stack in get_block_drops(name, None, props, check_tool=False):
                    server.entity_manager.create_item(*payload["pos"], stack.item_id, stack.count)

    @contextlib.contextmanager
    def patched(self):
        """Silence the network side of the handlers for the duration of the audit."""
        import handlers.play.blocks as hb
        import handlers.play.entities as he
        import handlers.play.players as hp
        import mods.bridge as bridge
        import world.inventory as inventory
        # modules that copy these functions at import time must be imported
        # before patching, or they would keep the stand-ins for good
        import handlers.player  # noqa: F401
        import world.inventory_interactions  # noqa: F401
        patches = [(hb, name, _noop) for name in (
            "_send_block_change", "_broadcast_block_change", "_broadcast_block_changes",
            "_broadcast_multi_block_changes", "_acknowledge_block_change", "_broadcast_block_break_effect",
            "_refresh_chunks_for_players", "broadcast_entity_spawn")]
        patches += [(he, "broadcast_entity_spawn", _noop), (inventory, "send_slot_update", _noop),
                    (inventory, "send_inventory_sync", _noop), (hp, "broadcast_player_equipment", _noop),
                    (bridge, "hook_block_place", lambda *a, **k: True),
                    (bridge, "hook_block_break", lambda *a, **k: True)]
        saved = [(mod, name, getattr(mod, name)) for mod, name, _ in patches if hasattr(mod, name)]
        from world.block_behavior import container_manager
        saved_reader = getattr(container_manager, "block_reader", None)
        for mod, name, value in patches:
            setattr(mod, name, value)
        hb.logger.addHandler(self.capture)
        propagate, level = hb.logger.propagate, hb.logger.level
        hb.logger.propagate = False
        hb.logger.setLevel(logging.WARNING)     # behaviour errors are swallowed as warnings
        self.loop = asyncio.new_event_loop()
        try:
            yield
        finally:
            self.loop.close()
            self.loop = None
            hb.logger.removeHandler(self.capture)
            hb.logger.propagate = propagate
            hb.logger.setLevel(level)
            for mod, name, value in saved:
                setattr(mod, name, value)
            container_manager.block_reader = saved_reader

    # ------------------------------------------------------------ rules
    def placing_item(self, name):
        """(item, how): how is None (normal), "wall", or "special" (bucket, flower pot, ...)."""
        from world.placement import ITEM_TO_BLOCK
        short = name.split(":")[1]
        if name in self.items and short != "air":
            return name, None
        by_block = {block: item for item, block in ITEM_TO_BLOCK.items()}
        if name in by_block:
            return by_block[name], None
        if short in _WALL_TORCHES:
            return "minecraft:" + _WALL_TORCHES[short], "wall"
        for suffix, floor in _WALL_SUFFIXES:
            if short.endswith(suffix):
                return "minecraft:" + short[: -len(suffix)] + floor, "wall"
        if short in _SPECIAL_ITEMS:
            return "minecraft:" + _SPECIAL_ITEMS[short], "special"
        if short.startswith("potted_"):
            return "minecraft:" + short[len("potted_"):], "special"
        if short.endswith("candle_cake"):
            return "minecraft:" + short[: -len("_cake")], "special"
        return None, "no_item"

    def support_for(self, short):
        """(support state at (0,63,0), extra blocks) for a valid vanilla placement on top of it."""
        env = {}
        if short in _ON_FARMLAND or short in ("attached_melon_stem", "attached_pumpkin_stem"):
            return self.S("farmland"), env
        if short == "nether_wart":
            return self.S("soul_sand"), env
        if short == "cactus":
            return self.S("sand"), env
        if short == "sugar_cane":
            env[(1, 63, 0)] = self.S("water")
            return self.S("sand"), env
        if short in ("lily_pad", "frogspawn"):
            return self.S("water"), env
        if short in ("kelp", "seagrass", "sea_pickle") or "coral" in short:
            env[(0, 64, 0)] = self.S("water")
            return self.stone, env
        if short == "small_dripleaf":
            return self.S("moss_block"), env
        if short in _ON_NYLIUM:
            return self.S("crimson_nylium"), env
        if short in ("chorus_flower", "chorus_plant"):
            return self.S("end_stone"), env
        if short.endswith("mushroom"):
            return self.S("mycelium"), env
        if short in _ON_DIRT:
            return self.S("grass_block"), env
        if short in ("flower_pot", "moss_carpet") or short.endswith(("leaves", "_block")) \
                or short.startswith("bamboo_"):
            return self.stone, env
        if any(key in short for key in _ON_DIRT_KEYS) or short.endswith("flower"):
            return self.S("grass_block"), env
        return self.stone, env

    def best_tool(self, block):
        tools = block.get("harvestTools")
        if tools:
            names = [self.item_by_id.get(int(t)) for t in tools]
            names = [n for n in names if n]
            for tier in ("netherite", "diamond", "iron", "stone", "wooden", "golden"):
                for n in names:
                    if n.startswith("minecraft:" + tier):
                        return n
            return names[0] if names else None
        material = block.get("material", "")
        for kind in ("pickaxe", "axe", "shovel", "hoe"):
            if f"mineable/{kind}" in material:
                return f"minecraft:diamond_{kind}"
        return None

    # ------------------------------------------------------------ checks
    def audit_block(self, block) -> dict:
        from world.block_behavior import get_block_hardness
        name = "minecraft:" + block["name"]
        short = block["name"]
        row = {"block": short, "category": category(short), "issues": []}
        issues = row["issues"]
        props = self.props_of(block["defaultState"])

        vanilla_h = -1.0 if block["hardness"] is None else float(block["hardness"])
        server_h = get_block_hardness(name)
        if abs(server_h - vanilla_h) > 1e-6:
            if vanilla_h == 0:
                issues.append(f"H0:原版瞬破 服务端硬度={server_h}")
            elif vanilla_h < 0 <= server_h:
                issues.append(f"H-:原版不可破坏 服务端硬度={server_h}")
            else:
                issues.append(f"H:硬度 原版={vanilla_h} 服务端={server_h}")

        placed = self.check_placement(name, short, props, row)
        self.check_dig(block, name, short, props, placed, vanilla_h, row)
        if is_interactive(short):
            self.check_interaction(name, short, placed or block["defaultState"], row)
        return row

    def placement_context(self, short, how):
        support, env = self.support_for(short)
        face, target, cursor = 1, (0, 63, 0), (0.5, 1.0, 0.5)
        if how == "wall" or short in _WALL_ONLY:
            env = dict(env)
            env[(0, 64, 0)] = self.S("jungle_log") if short == "cocoa" else self.stone
            if "coral" in short:
                env[(0, 64, -1)] = self.S("water")
            face, target, cursor, support = 2, (0, 64, 0), (0.5, 0.5, 0.0), None
        elif short in _CEILING_ONLY or short.endswith("hanging_sign"):
            env = {(0, 66, 0): self.stone}
            face, target, cursor, support = 0, (0, 66, 0), (0.5, 0.0, 0.5), None
        return support, env, face, target, cursor

    def check_placement(self, name, short, props, row):
        issues = row["issues"]
        item, how = self.placing_item(name)
        row["item"] = item
        if item is None or how == "special":
            row["place"] = "N/A"
            return None
        support, env, face, target, cursor = self.placement_context(short, how)
        if short in _ON_WATER:
            server, pos, state = self.place_on_water(item)
        else:
            server, pos, state = self.place(item, support, face, target=target, env=env, cursor=cursor)
        if self.capture.messages:
            row["place"] = "ERR"
            issues.append("P:放置异常 " + self.capture.messages[0][:100])
            return None
        if self.name_of(state) != name:
            row["place"] = "FAIL"
            got = self.name_of(state).split(":")[-1] if state is not None else None
            issues.append(f"P:放置失败(得到 {got})")
            return None
        row["place"] = "OK"
        x, y, z = pos
        if short.endswith("_door") or short in TALL_PLANTS:
            if self.name_of(self.get(server, x, y + 1, z)) != name:
                issues.append("S2:上半部分未放置")
        if short.endswith("_bed"):
            if not any(self.name_of(self.get(server, x + dx, y, z + dz)) == name
                       for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                issues.append("S2:床头未放置")

        if how is None and support not in (None, self.stone) and short not in _STONE_OK:
            # vanilla canSurvive: a plant cannot be put on bare stone
            _, _, on_stone = self.place(item, self.stone)
            if self.name_of(on_stone) == name:
                issues.append("V:无视放置条件(可放在石头上)")

        if short in _CONNECTING or short.endswith(_CONNECTING_SUFFIXES):
            neighbour = self.S(short)
            _, p2, joined = self.place(item, support, face, target=target, cursor=cursor,
                                       env={(1, 64, 0): neighbour})
            if self.props_of(joined).get("east") in (None, "false", "none"):
                issues.append("C:不与相邻方块连接")

        if self.full and how is None:
            self.check_orientation(item, name, short, props, support, env, face, target, cursor, issues)
        return state

    def check_orientation(self, item, name, short, props, support, env, face, target, cursor, issues):
        keys = [p for p in ("facing", "rotation", "axis", "half", "type", "face", "attachment", "hanging",
                            "orientation") if p in props]
        if short in TALL_PLANTS or short == "pitcher_crop":
            keys = [k for k in keys if k != "half"]       # always the lower half (S2 checks the upper one)
        if not keys:
            return
        seen = set()
        for yaw in (0.0, 90.0, 180.0, 270.0):
            for pitch in (30.0, -80.0, 80.0):
                _, _, state = self.place(item, support, face, yaw, pitch, target, env, cursor)
                if self.name_of(state) == name:
                    seen.add(tuple(self.props_of(state).get(k) for k in keys))
        for other_face, other_target, other_cursor in ((0, (0, 66, 0), (0.5, 0.0, 0.5)),
                                                       (3, (0, 64, 0), (0.5, 0.8, 1.0)),
                                                       (5, (0, 64, 0), (1.0, 0.8, 0.5))):
            extra = dict(env)
            extra[other_target] = support if support is not None and other_face != 0 else self.stone
            _, _, state = self.place(item, None, other_face, target=other_target, env=extra, cursor=other_cursor)
            if self.name_of(state) == name:
                seen.add(tuple(self.props_of(state).get(k) for k in keys))
        if len(seen) <= 1:
            issues.append(f"S:状态不随放置上下文变化 ({','.join(keys)})")

    def check_dig(self, block, name, short, props, placed, vanilla_h, row):
        from world.block_behavior import get_block_drops
        from world.inventory import ItemStack
        from world.placement import with_props
        issues = row["issues"]
        if vanilla_h < 0 or short in ("air", "cave_air", "void_air", "water", "lava", "bubble_column",
                                       "moving_piston"):
            row["dig"] = "N/A"
            return
        state = placed if placed is not None else block["defaultState"]
        server, entities = self.world()
        support, env = self.support_for(short)
        self.put(server, 0, 63, 0, support)
        for pos, extra in env.items():
            if pos != (0, 64, 0):
                self.put(server, *pos, extra)
        pos = (0, 64, 0)
        other = None
        if short.endswith("_door") or short in TALL_PLANTS:
            self.put(server, *pos, with_props(state, half="lower"))
            other = (0, 65, 0)
            self.put(server, *other, with_props(state, half="upper"))
        elif short.endswith("_bed"):
            facing = self.props_of(state).get("facing", "north")
            dx, dz = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}[facing]
            self.put(server, *pos, with_props(state, part="foot"))
            other = (dx, 64, dz)
            self.put(server, *other, with_props(state, part="head"))
        else:
            self.put(server, *pos, state)
        tool = self.best_tool(block)
        row["tool"] = tool
        del self.capture.messages[:]
        self.dig(server, pos, tool)
        if self.capture.messages:
            issues.append("D:挖掘异常 " + self.capture.messages[0][:100])
        if self.name_of(self.get(server, *pos)) == name:
            row["dig"] = "FAIL"
            issues.append("D:无法挖掉")
            return
        row["dig"] = "OK"
        if other is not None and self.name_of(self.get(server, *other)) == name:
            issues.append("D2:另一半未被移除")
        drops = Counter()
        for entity in entities:
            drops[entity.item_name] += entity.count
        row["drops"] = {k.split(":")[-1]: v for k, v in drops.items()}
        unknown = [k for k in drops if k not in self.items]
        if unknown:
            issues.append("LX:掉落不存在的物品 " + ",".join(k.split(":")[-1] for k in unknown))
        if block.get("drops") and not drops:
            # chance based tables (gravel, leaves...) get more tries. Leaves
            # drop nothing about 93% of the time (96% for jungle), so 40 tries
            # still missed on ~5% of runs; 400 brings that below 1e-7.
            stack = ItemStack(tool, 1) if tool else None
            if not any(get_block_drops(name, stack, self.props_of(state)) for _ in range(400)):
                issues.append("L:挖掘无掉落(原版有掉落)")

    def check_interaction(self, name, short, state, row):
        import handlers.play.blocks as hb
        from world.placement import with_props
        if short in _PROBE_PROPS:
            state = with_props(state, **_PROBE_PROPS[short])
        server, entities = self.world()
        self.put(server, 0, 64, 0, state)
        item = _PROBE_ITEM.get(short)
        conn = self.conn("minecraft:" + item if item else None,
                         gamemode="creative" if short.endswith(_OPERATOR_ONLY) else "survival")
        del self.capture.messages[:]
        face, cursor = _PROBE_HIT.get(short, (1, (0.5, 1.0, 0.5)))

        def held_item():
            stack = conn.inventory_obj.get_slot(0)
            return None if stack is None else (stack.item_id, stack.count, repr(stack.nbt))

        held_before = held_item()
        self.run(hb._use_item_on(conn, server, 0, 0, 64, 0, face, cursor))
        evidence = []
        if conn.sent:
            evidence.append("packets")
        if server.block_actions:
            evidence.append("block_event")
        if held_item() != held_before:
            evidence.append("held_item_changed")
        if self.get(server, 0, 64, 0) != state:
            evidence.append("state_changed")
        if entities:
            evidence.append("entity_spawned")
        if conn.food != 10:
            evidence.append("ate")
        if self.capture.messages:
            row["interact"] = "error"
            row["issues"].append("F:功能交互异常 " + self.capture.messages[0][:100])
        elif evidence:
            row["interact"] = "ok"
        else:
            row["interact"] = "none"
            row["issues"].append("F:功能交互无效")

    def audit(self) -> list[dict]:
        with self.patched():
            return [self.audit_block(block) for block in self.vanilla]


# --------------------------------------------------------------------------
# reports
# --------------------------------------------------------------------------

def issue_counts(rows) -> dict[str, int]:
    counts = Counter()
    for row in rows:
        for code in {issue.split(":")[0] for issue in row["issues"]}:
            counts[code] += 1
    return {code: counts.get(code, 0) for code in ISSUE_CODES}


def matrix(rows) -> str:
    columns = ("总数", "可放置", "放置N/A", "可挖掘掉落", "挖掘N/A", "状态正确", "功能方块", "交互可用", "全通过")
    per = defaultdict(Counter)
    for row in rows:
        codes = {issue.split(":")[0] for issue in row["issues"]}
        c = per[row["category"]]
        c["总数"] += 1
        if row.get("place") == "OK":
            c["可放置"] += 1
            if not codes & {"S", "S2", "V", "C"}:
                c["状态正确"] += 1
        elif row.get("place") == "N/A":
            c["放置N/A"] += 1
        if row.get("dig") == "N/A":
            c["挖掘N/A"] += 1
        elif row.get("dig") == "OK" and not codes & {"D", "D2", "L", "LX", "H0", "H-"}:
            c["可挖掘掉落"] += 1
        if "interact" in row:
            c["功能方块"] += 1
            if "F" not in codes:
                c["交互可用"] += 1
        if not codes - {"H"}:
            c["全通过"] += 1
    lines = ["| 类别 | " + " | ".join(columns) + " |", "|" + "---|" * (len(columns) + 1)]
    total = Counter()
    for cat, c in sorted(per.items(), key=lambda kv: -kv[1]["总数"]):
        lines.append(f"| {cat} | " + " | ".join(str(c[k]) for k in columns) + " |")
        total.update(c)
    lines.append("| **合计** | " + " | ".join(str(total[k]) for k in columns) + " |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--full", action="store_true", help="also sweep yaw/pitch/faces for orientation (slow)")
    parser.add_argument("--json", help="write every row to this file")
    parser.add_argument("--markdown", help="write the category matrix to this file")
    parser.add_argument("--native", action="store_true", help="use the C++ redstone engine")
    parser.add_argument("--issues", help="comma separated codes to list block by block")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.ERROR)
    rows = Auditor(full=args.full, native=args.native).audit()
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
    table = matrix(rows)
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as f:
            f.write(table + "\n")
    print(table)
    print(json.dumps(issue_counts(rows)))
    for code in (args.issues.split(",") if args.issues else ()):
        for row in rows:
            for issue in row["issues"]:
                if issue.split(":")[0] == code:
                    print(f"  {row['block']}: {issue}")


if __name__ == "__main__":
    main()
