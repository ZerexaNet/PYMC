# ============================================================
# PyMC - Block Behavior System
# Block interaction behaviors, container management,
# and block hardness/mining properties
# Minecraft 1.21.1
# ============================================================

"""
Block behavior system implementing interactions for all block types.

Key classes:
  - BlockBehavior: Base class for block interaction behaviors
  - ContainerData: Data for block-based containers
  - ContainerManager: Manages all block-based containers
  - BLOCK_BEHAVIORS: Registry of block name -> behavior

Key behaviors:
  - ChestBehavior: Open chest inventory
  - CraftingTableBehavior: Open 3x3 crafting grid
  - FurnaceBehavior: Open furnace interface
  - AnvilBehavior: Open anvil interface
  - EnchantingTableBehavior: Open enchanting interface
  - DoorBehavior: Toggle door open/closed
  - TrapdoorBehavior: Toggle trapdoor open/closed
  - FenceGateBehavior: Toggle fence gate open/closed
  - BedBehavior: Set respawn / skip night
  - SignBehavior: Open sign editor
  - CakeBehavior: Consume slice
  - FarmlandBehavior: Trample on jump
  - TNTBehavior: Ignite on use with flint & steel
  - NoteBlockBehavior: Cycle note pitch on use
  - WaterBehavior / LavaBehavior: Fluid behaviors
"""

import json
import logging
import os
import random
from pathlib import Path
from dataclasses import dataclass, field

from .chunk_io import STATE_ID_TO_BLOCK
from .inventory import ItemStack

logger = logging.getLogger("PyMC.方块行为")


# --------------------------------------------------
# Block Hardness & Tool Requirements
# --------------------------------------------------

# Block name -> (hardness, preferred_tool, tool_tier_required)
BLOCK_HARDNESS: dict[str, tuple[float, str | None, str | None]] = {
    # Unbreakable
    "minecraft:bedrock": (-1.0, None, None),
    "minecraft:command_block": (-1.0, None, None),
    "minecraft:barrier": (-1.0, None, None),
    "minecraft:end_portal_frame": (-1.0, None, None),
    "minecraft:reinforced_deepslate": (-1.0, None, None),

    # Instant break (hardness < 0.5)
    "minecraft:air": (0.0, None, None),
    "minecraft:torch": (0.0, None, None),
    "minecraft:short_grass": (0.0, None, None),
    "minecraft:tall_grass": (0.0, None, None),
    "minecraft:fern": (0.0, None, None),
    "minecraft:dead_bush": (0.0, None, None),
    "minecraft:dandelion": (0.0, None, None),
    "minecraft:poppy": (0.0, None, None),
    "minecraft:redstone": (0.0, None, None),
    "minecraft:redstone_torch": (0.0, None, None),
    "minecraft:sugar_cane": (0.0, None, None),
    "minecraft:flower_pot": (0.0, None, None),

    # Soft blocks (dirt, sand, etc.)
    "minecraft:dirt": (0.5, "shovel", None),
    "minecraft:grass_block": (0.6, "shovel", None),
    "minecraft:coarse_dirt": (0.5, "shovel", None),
    "minecraft:podzol": (0.5, "shovel", None),
    "minecraft:sand": (0.5, "shovel", None),
    "minecraft:red_sand": (0.5, "shovel", None),
    "minecraft:gravel": (0.6, "shovel", None),
    "minecraft:clay": (0.6, "shovel", None),
    "minecraft:snow": (0.2, "shovel", None),
    "minecraft:snow_block": (0.2, "shovel", None),
    "minecraft:soul_sand": (0.5, "shovel", None),
    "minecraft:mycelium": (0.6, "shovel", None),
    "minecraft:farmland": (0.6, "shovel", None),
    "minecraft:mud": (0.5, "shovel", None),
    "minecraft:muddy_mangrove_roots": (0.5, "shovel", None),

    # Wood blocks
    "minecraft:oak_planks": (2.0, "axe", None),
    "minecraft:spruce_planks": (2.0, "axe", None),
    "minecraft:birch_planks": (2.0, "axe", None),
    "minecraft:jungle_planks": (2.0, "axe", None),
    "minecraft:acacia_planks": (2.0, "axe", None),
    "minecraft:dark_oak_planks": (2.0, "axe", None),
    "minecraft:mangrove_planks": (2.0, "axe", None),
    "minecraft:bamboo_planks": (2.0, "axe", None),
    "minecraft:oak_log": (2.0, "axe", None),
    "minecraft:spruce_log": (2.0, "axe", None),
    "minecraft:birch_log": (2.0, "axe", None),
    "minecraft:jungle_log": (2.0, "axe", None),
    "minecraft:acacia_log": (2.0, "axe", None),
    "minecraft:dark_oak_log": (2.0, "axe", None),
    "minecraft:mangrove_log": (2.0, "axe", None),
    "minecraft:chest": (2.5, "axe", None),
    "minecraft:crafting_table": (2.5, "axe", None),
    "minecraft:oak_fence": (2.0, "axe", None),
    "minecraft:oak_fence_gate": (2.0, "axe", None),
    "minecraft:oak_door": (3.0, "axe", None),
    "minecraft:ladder": (0.4, None, None),
    "minecraft:bookshelf": (1.5, "axe", None),

    # Stone blocks (need pickaxe)
    "minecraft:stone": (1.5, "pickaxe", "wooden"),
    "minecraft:granite": (1.5, "pickaxe", "wooden"),
    "minecraft:polished_granite": (1.5, "pickaxe", "wooden"),
    "minecraft:diorite": (1.5, "pickaxe", "wooden"),
    "minecraft:polished_diorite": (1.5, "pickaxe", "wooden"),
    "minecraft:andesite": (1.5, "pickaxe", "wooden"),
    "minecraft:polished_andesite": (1.5, "pickaxe", "wooden"),
    "minecraft:cobblestone": (2.0, "pickaxe", "wooden"),
    "minecraft:mossy_cobblestone": (2.0, "pickaxe", "wooden"),
    "minecraft:stone_bricks": (1.5, "pickaxe", "wooden"),
    "minecraft:smooth_stone": (2.0, "pickaxe", "wooden"),
    "minecraft:furnace": (3.5, "pickaxe", "wooden"),
    "minecraft:blast_furnace": (3.5, "pickaxe", "wooden"),
    "minecraft:smoker": (3.5, "pickaxe", "wooden"),
    "minecraft:stonecutter": (3.5, "pickaxe", "wooden"),

    # Deepslate (harder, needs iron+ for ores)
    "minecraft:deepslate": (3.0, "pickaxe", "wooden"),
    "minecraft:cobbled_deepslate": (3.5, "pickaxe", "wooden"),
    "minecraft:polished_deepslate": (3.5, "pickaxe", "wooden"),
    "minecraft:deepslate_bricks": (3.5, "pickaxe", "wooden"),
    "minecraft:deepslate_tiles": (3.5, "pickaxe", "wooden"),

    # Ores
    "minecraft:coal_ore": (3.0, "pickaxe", "wooden"),
    "minecraft:deepslate_coal_ore": (4.5, "pickaxe", "wooden"),
    "minecraft:iron_ore": (3.0, "pickaxe", "stone"),
    "minecraft:deepslate_iron_ore": (4.5, "pickaxe", "stone"),
    "minecraft:copper_ore": (3.0, "pickaxe", "stone"),
    "minecraft:deepslate_copper_ore": (4.5, "pickaxe", "stone"),
    "minecraft:gold_ore": (3.0, "pickaxe", "iron"),
    "minecraft:deepslate_gold_ore": (4.5, "pickaxe", "iron"),
    "minecraft:redstone_ore": (3.0, "pickaxe", "iron"),
    "minecraft:deepslate_redstone_ore": (4.5, "pickaxe", "iron"),
    "minecraft:lapis_ore": (3.0, "pickaxe", "stone"),
    "minecraft:deepslate_lapis_ore": (4.5, "pickaxe", "stone"),
    "minecraft:diamond_ore": (3.0, "pickaxe", "iron"),
    "minecraft:deepslate_diamond_ore": (4.5, "pickaxe", "iron"),
    "minecraft:emerald_ore": (3.0, "pickaxe", "iron"),
    "minecraft:deepslate_emerald_ore": (4.5, "pickaxe", "iron"),

    # Metal blocks
    "minecraft:iron_block": (5.0, "pickaxe", "stone"),
    "minecraft:gold_block": (3.0, "pickaxe", "iron"),
    "minecraft:diamond_block": (5.0, "pickaxe", "iron"),
    "minecraft:netherite_block": (50.0, "pickaxe", "diamond"),
    "minecraft:emerald_block": (5.0, "pickaxe", "iron"),
    "minecraft:lapis_block": (3.0, "pickaxe", "stone"),
    "minecraft:redstone_block": (5.0, "pickaxe", "wooden"),
    "minecraft:copper_block": (3.0, "pickaxe", "stone"),

    # Obsidian
    "minecraft:obsidian": (50.0, "pickaxe", "diamond"),
    "minecraft:crying_obsidian": (50.0, "pickaxe", "diamond"),

    # Functional blocks
    "minecraft:anvil": (5.0, "pickaxe", "wooden"),
    "minecraft:chipped_anvil": (5.0, "pickaxe", "wooden"),
    "minecraft:damaged_anvil": (5.0, "pickaxe", "wooden"),
    "minecraft:ender_chest": (22.5, "pickaxe", "wooden"),
    "minecraft:cauldron": (2.0, "pickaxe", "wooden"),
    "minecraft:hopper": (3.0, "pickaxe", "wooden"),
    "minecraft:piston": (1.5, "pickaxe", "wooden"),
    "minecraft:sticky_piston": (1.5, "pickaxe", "wooden"),
    "minecraft:dispenser": (3.5, "pickaxe", "wooden"),
    "minecraft:dropper": (3.5, "pickaxe", "wooden"),
    "minecraft:observer": (3.5, "pickaxe", "wooden"),
    "minecraft:repeater": (0.0, None, None),
    "minecraft:comparator": (0.0, None, None),
    "minecraft:enchanting_table": (5.0, "pickaxe", "wooden"),

    # Misc
    "minecraft:glass": (0.3, None, None),
    "minecraft:glowstone": (0.3, None, None),
    "minecraft:ice": (0.5, "pickaxe", None),
    "minecraft:packed_ice": (0.5, "pickaxe", None),
    "minecraft:blue_ice": (2.8, "pickaxe", None),
    "minecraft:iron_door": (5.0, "pickaxe", "wooden"),
    "minecraft:iron_trapdoor": (5.0, "pickaxe", "wooden"),

    # Nether blocks
    "minecraft:netherrack": (0.4, "pickaxe", "wooden"),
    "minecraft:nether_bricks": (2.0, "pickaxe", "wooden"),
    "minecraft:basalt": (1.25, "pickaxe", "wooden"),
    "minecraft:blackstone": (1.5, "pickaxe", "wooden"),
    "minecraft:ancient_debris": (30.0, "pickaxe", "diamond"),
    "minecraft:quartz_ore": (3.0, "pickaxe", "wooden"),

    # End blocks
    "minecraft:end_stone": (3.0, "pickaxe", "wooden"),
    "minecraft:end_stone_bricks": (3.0, "pickaxe", "wooden"),

    # Organic / plants
    "minecraft:oak_leaves": (0.2, "hoe", None),
    "minecraft:cactus": (0.4, None, None),
    "minecraft:pumpkin": (1.0, "axe", None),
    "minecraft:melon_block": (1.0, None, None),

    # Wool (shears)
    "minecraft:white_wool": (0.8, "shears", None),

    # Cake
    "minecraft:cake": (0.5, None, None),

    # Beds
    "minecraft:white_bed": (0.2, None, None),

    # TNT
    "minecraft:tnt": (0.0, None, None),

    # Fluids
    "minecraft:water": (100.0, None, None),
    "minecraft:lava": (100.0, None, None),

    # Sponge
    "minecraft:sponge": (0.6, "hoe", None),
    "minecraft:wet_sponge": (0.6, "hoe", None),

    # Rails
    "minecraft:rail": (0.7, "pickaxe", None),
    "minecraft:powered_rail": (0.7, "pickaxe", None),
    "minecraft:detector_rail": (0.7, "pickaxe", None),
    "minecraft:activator_rail": (0.7, "pickaxe", None),

    # Sign
    "minecraft:oak_sign": (1.0, "axe", None),
    "minecraft:oak_wall_sign": (1.0, "axe", None),

    # Trapdoor
    "minecraft:oak_trapdoor": (3.0, "axe", None),
    "minecraft:iron_trapdoor": (5.0, "pickaxe", "wooden"),

    # Note block
    "minecraft:note_block": (0.8, "axe", None),

    # Jukebox
    "minecraft:jukebox": (0.8, "axe", None),
}


# Tool tier ordering for tier requirements
_TIER_ORDER = {"wooden": 0, "stone": 1, "iron": 2, "diamond": 3, "golden": 0, "netherite": 4}


def get_block_hardness(block_name: str) -> float:
    """Vanilla destroy time from blocks.json (0 = instant, -1 = unbreakable); the old table is the fallback."""
    hardness = _vanilla_hardness().get(block_name)
    if hardness is not None:
        return hardness
    info = BLOCK_HARDNESS.get(block_name)
    if info is not None:
        return info[0]
    return 1.5  # Default for unknown blocks


def _vanilla_hardness() -> dict[str, float]:
    global _VANILLA_HARDNESS
    try:
        return _VANILLA_HARDNESS
    except NameError:
        pass
    import json
    from .chunk_io import _find_blocks_json
    table: dict[str, float] = {}
    try:
        with open(_find_blocks_json(), "r", encoding="utf-8") as f:
            for block in json.load(f):
                hardness = block.get("hardness")
                table["minecraft:" + block["name"]] = -1.0 if hardness is None else float(hardness)
    except (OSError, ValueError):
        table = {}
    _VANILLA_HARDNESS = table
    return table


def get_block_tool(block_name: str) -> str | None:
    """Get the preferred tool type for a block."""
    info = BLOCK_HARDNESS.get(block_name)
    if info is not None:
        return info[1]
    return None


def get_block_tier_required(block_name: str) -> str | None:
    """Get the minimum tool tier required to mine a block."""
    info = BLOCK_HARDNESS.get(block_name)
    if info is not None:
        return info[2]
    return None


def _harvest_tools() -> dict[str, frozenset[int]]:
    """Blocks that need the correct tool for drops -> protocol ids of the tools that work."""
    global _HARVEST_TOOLS
    try:
        return _HARVEST_TOOLS
    except NameError:
        pass
    import json
    from .chunk_io import _find_blocks_json
    table: dict[str, frozenset[int]] = {}
    try:
        with open(_find_blocks_json(), "r", encoding="utf-8") as f:
            for block in json.load(f):
                tools = block.get("harvestTools")
                if tools:
                    table["minecraft:" + block["name"]] = frozenset(int(k) for k in tools)
    except (OSError, ValueError):
        table = {}
    _HARVEST_TOOLS = table
    return table


def can_harvest_block(block_name: str, tool_item: ItemStack | None) -> bool:
    """
    Vanilla requiresCorrectToolForDrops: most blocks drop with any tool (or
    none); stone, ores, metal blocks... only with a tool of the right type
    and tier.
    """
    if block_name == "minecraft:air":
        return False
    tools = _harvest_tools()
    if tools:
        required = tools.get(block_name)
        if required is None:
            return True
        if tool_item is None or tool_item.is_empty:
            return False
        from .inventory import item_name_to_protocol_id
        return item_name_to_protocol_id(tool_item.item_id) in required

    preferred_tool = get_block_tool(block_name)
    tier_required = get_block_tier_required(block_name)

    if preferred_tool is None:
        return True  # No tool required

    if tool_item is None or tool_item.is_empty:
        return False  # Needs a tool but has none

    tool_type = tool_item.get_tool_type()
    if tool_type != preferred_tool:
        return False  # Wrong tool type

    if tier_required is not None:
        tool_tier = tool_item.get_tool_tier()
        tool_tier_level = _TIER_ORDER.get(tool_tier, 0) if tool_tier else 0
        required_tier_level = _TIER_ORDER.get(tier_required, 0)
        if tool_tier_level < required_tier_level:
            return False  # Tier too low

    return True


# --------------------------------------------------
# Block Drop Table
# --------------------------------------------------

# Block name -> list of (item_name, count_min, count_max, requires_tool)
BLOCK_DROPS: dict[str, list[tuple[str, int, int, bool]]] = {
    # Stone-type blocks drop themselves or cobblestone
    "minecraft:stone": [("minecraft:cobblestone", 1, 1, True)],
    "minecraft:cobblestone": [("minecraft:cobblestone", 1, 1, True)],
    "minecraft:granite": [("minecraft:granite", 1, 1, True)],
    "minecraft:polished_granite": [("minecraft:polished_granite", 1, 1, True)],
    "minecraft:diorite": [("minecraft:diorite", 1, 1, True)],
    "minecraft:polished_diorite": [("minecraft:polished_diorite", 1, 1, True)],
    "minecraft:andesite": [("minecraft:andesite", 1, 1, True)],
    "minecraft:polished_andesite": [("minecraft:polished_andesite", 1, 1, True)],
    "minecraft:grass_block": [("minecraft:dirt", 1, 1, False)],
    "minecraft:dirt": [("minecraft:dirt", 1, 1, False)],
    "minecraft:coarse_dirt": [("minecraft:coarse_dirt", 1, 1, False)],
    "minecraft:podzol": [("minecraft:podzol", 1, 1, False)],
    "minecraft:oak_planks": [("minecraft:oak_planks", 1, 1, False)],
    "minecraft:sand": [("minecraft:sand", 1, 1, False)],
    "minecraft:red_sand": [("minecraft:red_sand", 1, 1, False)],
    "minecraft:gravel": [("minecraft:gravel", 1, 1, False)],
    "minecraft:glass": [],  # Drops nothing
    "minecraft:torch": [("minecraft:torch", 1, 1, False)],

    # Ores
    "minecraft:coal_ore": [("minecraft:coal", 1, 1, True)],
    "minecraft:deepslate_coal_ore": [("minecraft:coal", 1, 1, True)],
    "minecraft:iron_ore": [("minecraft:raw_iron", 1, 1, True)],
    "minecraft:deepslate_iron_ore": [("minecraft:raw_iron", 1, 1, True)],
    "minecraft:gold_ore": [("minecraft:raw_gold", 1, 1, True)],
    "minecraft:deepslate_gold_ore": [("minecraft:raw_gold", 1, 1, True)],
    "minecraft:diamond_ore": [("minecraft:diamond", 1, 1, True)],
    "minecraft:deepslate_diamond_ore": [("minecraft:diamond", 1, 1, True)],
    "minecraft:emerald_ore": [("minecraft:emerald", 1, 1, True)],
    "minecraft:deepslate_emerald_ore": [("minecraft:emerald", 1, 1, True)],
    "minecraft:lapis_ore": [("minecraft:lapis_lazuli", 4, 9, True)],
    "minecraft:deepslate_lapis_ore": [("minecraft:lapis_lazuli", 4, 9, True)],
    "minecraft:redstone_ore": [("minecraft:redstone", 4, 5, True)],
    "minecraft:deepslate_redstone_ore": [("minecraft:redstone", 4, 5, True)],
    "minecraft:copper_ore": [("minecraft:raw_copper", 2, 3, True)],
    "minecraft:deepslate_copper_ore": [("minecraft:raw_copper", 2, 3, True)],
    "minecraft:nether_gold_ore": [("minecraft:gold_nugget", 2, 6, True)],
    "minecraft:quartz_ore": [("minecraft:quartz", 1, 1, True)],

    # Metal blocks
    "minecraft:iron_block": [("minecraft:iron_block", 1, 1, True)],
    "minecraft:gold_block": [("minecraft:gold_block", 1, 1, True)],
    "minecraft:diamond_block": [("minecraft:diamond_block", 1, 1, True)],
    "minecraft:emerald_block": [("minecraft:emerald_block", 1, 1, True)],
    "minecraft:lapis_block": [("minecraft:lapis_block", 1, 1, True)],
    "minecraft:redstone_block": [("minecraft:redstone_block", 1, 1, True)],
    "minecraft:copper_block": [("minecraft:copper_block", 1, 1, True)],

    # Functional blocks
    "minecraft:chest": [("minecraft:chest", 1, 1, False)],
    "minecraft:crafting_table": [("minecraft:crafting_table", 1, 1, False)],
    "minecraft:furnace": [("minecraft:furnace", 1, 1, True)],
    "minecraft:blast_furnace": [("minecraft:blast_furnace", 1, 1, True)],
    "minecraft:anvil": [("minecraft:anvil", 1, 1, True)],
    "minecraft:ender_chest": [("minecraft:ender_chest", 1, 1, True)],
    "minecraft:cauldron": [("minecraft:cauldron", 1, 1, True)],
    "minecraft:hopper": [("minecraft:hopper", 1, 1, True)],
    "minecraft:piston": [("minecraft:piston", 1, 1, True)],
    "minecraft:sticky_piston": [("minecraft:sticky_piston", 1, 1, True)],
    "minecraft:dispenser": [("minecraft:dispenser", 1, 1, True)],
    "minecraft:dropper": [("minecraft:dropper", 1, 1, True)],
    "minecraft:observer": [("minecraft:observer", 1, 1, True)],
    "minecraft:enchanting_table": [("minecraft:enchanting_table", 1, 1, True)],

    # Decorative
    "minecraft:bookshelf": [("minecraft:book", 0, 3, False)],
    "minecraft:ice": [],  # Drops nothing without silk touch
    "minecraft:packed_ice": [("minecraft:packed_ice", 1, 1, True)],
    "minecraft:blue_ice": [("minecraft:blue_ice", 1, 1, True)],

    # Nether
    "minecraft:netherrack": [("minecraft:netherrack", 1, 1, True)],
    "minecraft:nether_bricks": [("minecraft:nether_bricks", 1, 1, True)],
    "minecraft:basalt": [("minecraft:basalt", 1, 1, True)],
    "minecraft:blackstone": [("minecraft:blackstone", 1, 1, True)],
    "minecraft:ancient_debris": [("minecraft:ancient_debris", 1, 1, True)],

    # End
    "minecraft:end_stone": [("minecraft:end_stone", 1, 1, True)],

    # Organic
    "minecraft:white_wool": [("minecraft:white_wool", 1, 1, False)],
    "minecraft:cactus": [("minecraft:cactus", 1, 1, False)],

    # Beds drop themselves
    "minecraft:white_bed": [("minecraft:white_bed", 1, 1, False)],

    # TNT
    "minecraft:tnt": [("minecraft:tnt", 1, 1, False)],

    # Rails
    "minecraft:rail": [("minecraft:rail", 1, 1, True)],
    "minecraft:powered_rail": [("minecraft:powered_rail", 1, 1, True)],
    "minecraft:detector_rail": [("minecraft:detector_rail", 1, 1, True)],
    "minecraft:activator_rail": [("minecraft:activator_rail", 1, 1, True)],

    # Signs
    "minecraft:oak_sign": [("minecraft:oak_sign", 1, 1, False)],
    "minecraft:oak_wall_sign": [("minecraft:oak_sign", 1, 1, False)],

    # Deepslate
    "minecraft:deepslate": [("minecraft:cobbled_deepslate", 1, 1, True)],
    "minecraft:cobbled_deepslate": [("minecraft:cobbled_deepslate", 1, 1, True)],
    "minecraft:polished_deepslate": [("minecraft:polished_deepslate", 1, 1, True)],
    "minecraft:deepslate_bricks": [("minecraft:deepslate_bricks", 1, 1, True)],
    "minecraft:deepslate_tiles": [("minecraft:deepslate_tiles", 1, 1, True)],

    # Note block
    "minecraft:note_block": [("minecraft:note_block", 1, 1, False)],

    # Jukebox
    "minecraft:jukebox": [("minecraft:jukebox", 1, 1, False)],
}


# Vanilla leaves loot table: leaf type -> sapling-like drop (None: no sapling)
LEAF_SAPLINGS: dict[str, str | None] = {
    "minecraft:oak_leaves": "minecraft:oak_sapling",
    "minecraft:spruce_leaves": "minecraft:spruce_sapling",
    "minecraft:birch_leaves": "minecraft:birch_sapling",
    "minecraft:jungle_leaves": "minecraft:jungle_sapling",
    "minecraft:acacia_leaves": "minecraft:acacia_sapling",
    "minecraft:dark_oak_leaves": "minecraft:dark_oak_sapling",
    "minecraft:cherry_leaves": "minecraft:cherry_sapling",
    "minecraft:azalea_leaves": "minecraft:azalea",
    "minecraft:flowering_azalea_leaves": "minecraft:flowering_azalea",
    "minecraft:mangrove_leaves": None,
}
# chance per Fortune level 0, 1, 2, 3 (4+ for sticks/apples), as in the loot tables
_SAPLING_CHANCES = (1 / 20, 1 / 16, 1 / 12, 1 / 10)
_JUNGLE_SAPLING_CHANCES = (1 / 40, 1 / 36, 1 / 32, 1 / 24)
_STICK_CHANCES = (1 / 50, 1 / 45, 1 / 40, 1 / 30, 1 / 10)
_APPLE_CHANCES = (1 / 200, 1 / 180, 1 / 160, 1 / 120, 1 / 40)


def _enchantment(tool_item, name: str) -> int:
    if tool_item is None:
        return 0
    from .item_properties import get_enchantment_level
    return max(get_enchantment_level(tool_item, name),
               get_enchantment_level(tool_item, "minecraft:" + name))


def _leaf_drops(block_name: str, tool_item, rng=random) -> list[ItemStack]:
    """Leaves: themselves with shears/Silk Touch, otherwise chance-based saplings, sticks, apples."""
    tool_id = getattr(tool_item, "item_id", None) if tool_item is not None else None
    if tool_id == "minecraft:shears" or _enchantment(tool_item, "silk_touch") > 0:
        return [ItemStack(block_name, 1)]
    fortune = min(_enchantment(tool_item, "fortune"), 4)
    drops: list[ItemStack] = []
    sapling = LEAF_SAPLINGS.get(block_name)
    if sapling is not None:
        chances = _JUNGLE_SAPLING_CHANCES if block_name == "minecraft:jungle_leaves" else _SAPLING_CHANCES
        if rng.random() < chances[min(fortune, 3)]:
            drops.append(ItemStack(sapling, 1))
    if rng.random() < _STICK_CHANCES[fortune]:
        drops.append(ItemStack("minecraft:stick", rng.randint(1, 2)))
    if block_name in ("minecraft:oak_leaves", "minecraft:dark_oak_leaves"):
        if rng.random() < _APPLE_CHANCES[fortune]:
            drops.append(ItemStack("minecraft:apple", 1))
    return drops


# Blocks that use another block's loot table (vanilla BlockBehaviour.Properties.dropsLike)
_DROPS_LIKE_SUFFIXES = (
    ("_wall_hanging_sign", "_hanging_sign"), ("_wall_sign", "_sign"), ("_wall_banner", "_banner"),
    ("_wall_head", "_head"), ("_wall_skull", "_skull"), ("_coral_wall_fan", "_coral_fan"),
    ("wall_torch", "torch"),   # wall_torch, soul_wall_torch, redstone_wall_torch
)
# No loot table and no drop in vanilla (breaking the head breaks the piston base instead)
_NO_DROPS = frozenset({"minecraft:piston_head", "minecraft:moving_piston"})


def loot_table_block(block_name: str) -> str:
    """The block whose loot table ``block_name`` drops (itself unless it is a wall variant)."""
    from .loot import loot_tables
    short = block_name.split(":")[-1]
    if loot_tables.has("blocks/" + short):
        return block_name
    for suffix, replacement in _DROPS_LIKE_SUFFIXES:
        if short.endswith(suffix):
            floor = short[: -len(suffix)] + replacement
            if loot_tables.has("blocks/" + floor):
                return "minecraft:" + floor
    return block_name


def get_block_drops(block_name: str, tool_item: ItemStack | None = None,
                    state_props: dict | None = None,
                    explosion_radius: float | None = None,
                    check_tool: bool = True, rng: random.Random | None = None) -> list[ItemStack]:
    """
    Get the items dropped when a block is broken: the vanilla block loot
    table (Fortune, Silk Touch, shears, chances, crop ages...), after the
    vanilla "needs the correct tool" check. ``check_tool=False`` is
    Block.dropResources without a player (a door half removed by a shape
    update, a block destroyed by a piston): no tool check.
    """
    from .loot import LootContext, loot_tables
    from .inventory import is_known_item
    if block_name in _NO_DROPS:
        return []
    loot_block = loot_table_block(block_name)
    table = "blocks/" + loot_block.split(":")[-1]
    if loot_tables.has(table):
        if check_tool and explosion_radius is None and not can_harvest_block(block_name, tool_item):
            return []
        ctx = LootContext(tool=tool_item, block_state=dict(state_props or {}),
                          block_name=loot_block, explosion_radius=explosion_radius)
        if rng is not None:
            ctx.rng = rng
        merged: dict[str, int] = {}
        for item_id, count in loot_tables.roll(table, ctx):
            merged[item_id] = merged.get(item_id, 0) + count
        return [ItemStack(item_id, count) for item_id, count in merged.items() if count > 0]

    if block_name in LEAF_SAPLINGS:
        return _leaf_drops(block_name, tool_item)
    drops = BLOCK_DROPS.get(block_name, [])

    if not drops:
        # Default: block drops itself if it can be harvested (and is an item at all)
        if is_known_item(block_name) and can_harvest_block(block_name, tool_item):
            return [ItemStack(block_name, 1)]
        return []

    result = []
    for item_name, min_count, max_count, requires_tool in drops:
        if requires_tool and not can_harvest_block(block_name, tool_item):
            continue
        count = random.randint(min_count, max_count) if min_count != max_count else min_count
        if count > 0:
            result.append(ItemStack(item_name, count))

    return result


# --------------------------------------------------
# Block Behavior Base Class
# --------------------------------------------------

class BlockBehavior:
    """Base class for block interaction behaviors."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        """
        Called when player right-clicks a block.
        Return True if action was taken (prevents block placement).
        """
        return False

    @staticmethod
    async def on_place(conn, server, x: int, y: int, z: int,
                       face: int) -> bool:
        """
        Called when a block is placed.
        Return True if placement succeeded.
        """
        return True

    @staticmethod
    async def on_step_on(conn, server, x: int, y: int, z: int) -> None:
        """Called when an entity steps on this block."""

    @staticmethod
    async def on_projectile_hit(conn, server, x: int, y: int, z: int) -> None:
        """Called when a projectile hits this block."""

    @staticmethod
    def is_solid() -> bool:
        """Whether this block is solid (entities can't pass through)."""
        return True

    @staticmethod
    def is_transparent() -> bool:
        """Whether light passes through this block."""
        return False

    @staticmethod
    def get_hardness() -> float:
        """Block hardness value."""
        return 1.5

    @staticmethod
    def is_interactive() -> bool:
        """Whether this block has a right-click interaction."""
        return False


# --------------------------------------------------
# Container System
# --------------------------------------------------

# block entities kept in the container store that are not inventories for hoppers or comparators
# (world/block_entities.py): type -> slot count
BLOCK_ENTITY_SLOTS = {"sign": 0, "hanging_sign": 0, "chiseled_bookshelf": 6, "decorated_pot": 1, "jukebox": 1,
                      "campfire": 4, "beacon": 1, "lectern": 1}


@dataclass
class ContainerData:
    """Data for a block-based container."""
    type: str  # "chest", "furnace", "hopper", etc.
    items: list[ItemStack | None] = field(default_factory=list)
    viewers: set[int] = field(default_factory=set)  # Entity IDs of viewers

    # Furnace-specific
    burn_time: int = 0       # Remaining fuel burn time
    cook_time: int = 0       # Current cook progress
    cook_time_total: int = 0 # Total cook time for current recipe
    brew_time: int = 0       # Brewing stand: ticks left in the current brew
    brew_fuel: int = 0       # Brewing stand: brew fuel units left (one blaze powder = 20)
    enchant_seed: int = 0    # Enchanting table: seed of the offers (changes after each enchant)
    enchant_offers: list = field(default_factory=list)   # Enchanting table: current offers (not saved)
    anvil_cost: int = 0      # Anvil: levels the current result costs (not saved)
    extra: dict = field(default_factory=dict)   # block entity data that is not items (sign text...), JSON-safe

    def __post_init__(self):
        if not self.items:
            if self.type == "chest":
                self.items = [None] * 27
            elif self.type == "furnace":
                self.items = [None] * 3  # 0=input, 1=fuel, 2=output
            elif self.type == "blast_furnace":
                self.items = [None] * 3
            elif self.type == "smoker":
                self.items = [None] * 3
            elif self.type == "hopper":
                self.items = [None] * 5
            elif self.type == "brewing_stand":
                self.items = [None] * 5  # 0-2 bottles, 3 ingredient, 4 blaze powder
            elif self.type == "enchanting_table":
                self.items = [None] * 2  # 0 item, 1 lapis lazuli
                if not self.enchant_seed:
                    import random as _random
                    self.enchant_seed = _random.getrandbits(31)
            elif self.type == "anvil":
                self.items = [None] * 3  # 0 left, 1 right, 2 result
            elif self.type in ("dropper", "dispenser", "crafter"):
                self.items = [None] * 9
            elif self.type in BLOCK_ENTITY_SLOTS:
                self.items = [None] * BLOCK_ENTITY_SLOTS[self.type]
            elif self.type in _workstation_slots():
                self.items = [None] * _workstation_slots()[self.type]   # inputs, then the result
            else:
                self.items = [None] * 27

    def to_dict(self) -> dict:
        """Serialize container data for world storage."""
        items = [None if item is None or item.is_empty else item.to_dict()
                 for item in self.items]
        return {
            "type": self.type,
            "items": items,
            "burn_time": self.burn_time,
            "cook_time": self.cook_time,
            "cook_time_total": self.cook_time_total,
            "brew_time": self.brew_time,
            "brew_fuel": self.brew_fuel,
            "enchant_seed": self.enchant_seed,
            **({"extra": self.extra} if self.extra else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'ContainerData':
        """Deserialize container data from world storage."""
        container = cls(type=data.get("type", "chest"))
        raw_items = data.get("items", [])
        if isinstance(raw_items, list):
            container.items = [ItemStack.from_dict(item) if item else None
                               for item in raw_items]
        container.burn_time = int(data.get("burn_time", 0))
        container.cook_time = int(data.get("cook_time", 0))
        container.cook_time_total = int(data.get("cook_time_total", 0))
        container.brew_time = int(data.get("brew_time", 0))
        container.brew_fuel = int(data.get("brew_fuel", 0))
        container.enchant_seed = int(data.get("enchant_seed", 0))
        extra = data.get("extra")
        if isinstance(extra, dict):
            container.extra = extra
        return container


class ContainerManager:
    """Manages all block-based containers in the world."""

    def __init__(self):
        self.containers: dict[tuple[int, int, int], ContainerData] = {}
        self._next_window_id = 1

    def get_container(self, x: int, y: int, z: int) -> ContainerData | None:
        """Get container data at a position."""
        return self.containers.get((x, y, z))

    def create_container(self, x: int, y: int, z: int,
                          container_type: str = "chest") -> ContainerData:
        """Create a new container at a position."""
        container = ContainerData(type=container_type)
        self.containers[(x, y, z)] = container
        return container

    def remove_container(self, x: int, y: int, z: int):
        """Remove a container when the block is broken."""
        container = self.containers.pop((x, y, z), None)
        if container is not None:
            container.viewers.clear()

    def get_or_create(self, x: int, y: int, z: int,
                       container_type: str = "chest") -> ContainerData:
        """Get existing container or create a new one."""
        container = self.get_container(x, y, z)
        if container is None:
            container = self.create_container(x, y, z, container_type)
        return container

    def allocate_window_id(self) -> int:
        """Allocate a new window ID for container interaction."""
        wid = self._next_window_id
        self._next_window_id = (self._next_window_id + 1) % 100
        if wid == 0:
            wid = 1
        return wid

    def add_viewer(self, x: int, y: int, z: int, entity_id: int):
        """Add a player as a viewer of a container."""
        container = self.get_container(x, y, z)
        if container is not None:
            container.viewers.add(entity_id)

    def remove_viewer(self, x: int, y: int, z: int, entity_id: int):
        """Remove a player from container viewers."""
        container = self.get_container(x, y, z)
        if container is not None:
            container.viewers.discard(entity_id)

    def serialize(self) -> dict:
        """Serialize all block containers and the window-ID counter."""
        containers = {}
        for (x, y, z), container in self.containers.items():
            containers[f"{x},{y},{z}"] = container.to_dict()
        return {
            "next_window_id": self._next_window_id,
            "containers": containers,
        }

    def deserialize(self, data: dict) -> bool:
        """Replace current containers with serialized data."""
        if not isinstance(data, dict):
            return False
        raw_containers = data.get("containers", {})
        if not isinstance(raw_containers, dict):
            return False
        self.containers.clear()
        from .block_entities import reset_index
        reset_index()
        for key, raw in raw_containers.items():
            try:
                parts = key.split(",")
                if len(parts) != 3:
                    continue
                x, y, z = (int(part) for part in parts)
                self.containers[(x, y, z)] = ContainerData.from_dict(raw)
            except (TypeError, ValueError):
                continue
        try:
            self._next_window_id = int(data.get("next_window_id", 1))
        except (TypeError, ValueError):
            self._next_window_id = 1
        return True

    def _container_data_path(self, world_dir) -> Path:
        return Path(world_dir) / "containers.json"

    def save(self, world_dir):
        """Persist block container data to ``<world>/containers.json``."""
        path = self._container_data_path(world_dir)
        tmp_path = path.with_suffix(".json.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.serialize(), f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
            logger.debug(f"已保存 {len(self.containers)} 个方块容器到 {path}")
        except Exception as e:
            logger.error(f"Failed to save container data: {e}")
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass

    def load(self, world_dir) -> bool:
        """Load block container data from ``<world>/containers.json``."""
        path = self._container_data_path(world_dir)
        if not path.exists():
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if self.deserialize(data):
                logger.debug(f"已加载 {len(self.containers)} 个方块容器 (来自 {path})")
                return True
        except Exception as e:
            logger.error(f"Failed to load container data: {e}")
        return False

    def tick_furnaces(self, server):
        """Tick all active furnaces (process smelting)."""
        from .crafting import FUEL_VALUES

        for (x, y, z), container in self.containers.items():
            if container.type not in ("furnace", "blast_furnace", "smoker"):
                continue

            # Furnace slot layout: 0=input, 1=fuel, 2=output
            input_item = container.items[0] if len(container.items) > 0 else None
            fuel_item = container.items[1] if len(container.items) > 1 else None
            output_item = container.items[2] if len(container.items) > 2 else None

            # Check if we can smelt
            can_smelt = False
            smelt_result = None

            if input_item is not None and not input_item.is_empty:
                smelt_result = furnace_recipe(container.type, input_item.item_id)
                if smelt_result is not None:
                    result_item = smelt_result[0]
                    # Check if output slot can accept the result
                    if output_item is None or output_item.is_empty:
                        can_smelt = True
                    elif output_item.item_id == result_item and output_item.count < 64:
                        can_smelt = True

            # Consume fuel if needed
            if can_smelt and container.burn_time <= 0:
                if fuel_item is not None and not fuel_item.is_empty:
                    burn_time = FUEL_VALUES.get(fuel_item.item_id, 0)
                    if burn_time > 0:
                        container.burn_time = burn_time
                        fuel_item.count -= 1
                        if fuel_item.count <= 0:
                            container.items[1] = None

            # Process smelting
            if can_smelt and container.burn_time > 0:
                container.burn_time -= 1

                # blast furnaces and smokers are faster through their own recipes' cooking times
                container.cook_time += 1

                if container.cook_time_total == 0 and smelt_result:
                    container.cook_time_total = smelt_result[2]

                if container.cook_time >= container.cook_time_total:
                    # Smelting complete
                    container.cook_time = 0
                    container.cook_time_total = 0

                    if input_item is not None:
                        input_item.count -= 1
                        if input_item.count <= 0:
                            container.items[0] = None

                    result_item_name = smelt_result[0] if smelt_result else "minecraft:air"
                    if output_item is None or output_item.is_empty:
                        container.items[2] = ItemStack(result_item_name, 1)
                    elif output_item.item_id == result_item_name:
                        output_item.count += 1
            else:
                # Not smelting - cool down
                if container.cook_time > 0:
                    container.cook_time = max(0, container.cook_time - 2)


# Global container manager
container_manager = ContainerManager()

# AbstractFurnaceBlockEntity's recipe type per furnace block
FURNACE_RECIPE_TYPES = {"furnace": "smelting", "blast_furnace": "blasting", "smoker": "smoking"}


def furnace_recipe(furnace_type: str, item_id: str):
    """(result_item, experience, cooking_time) of the furnace's recipe type for an item, or None."""
    from .crafting import crafting_system, vanilla_recipes
    if vanilla_recipes.loaded:
        recipe = vanilla_recipes.cooking_recipe(FURNACE_RECIPE_TYPES.get(furnace_type, "smelting"), item_id)
        return None if recipe is None else (recipe["result"][0], recipe["experience"], recipe["cookingtime"])
    return crafting_system.check_smelting(item_id) if furnace_type == "furnace" else None


# --------------------------------------------------
# Double chests (ChestBlock / CompoundContainer)
# --------------------------------------------------

_CW = {"north": "east", "east": "south", "south": "west", "west": "north"}
_CCW = {v: k for k, v in _CW.items()}
_STEP = {"north": (0, 0, -1), "south": (0, 0, 1), "west": (-1, 0, 0), "east": (1, 0, 0)}


def _read_block(x: int, y: int, z: int):
    reader = getattr(container_manager, "block_reader", None)
    if reader is None:
        return None
    try:
        return reader(x, y, z)
    except Exception:
        return None


def chest_halves(x: int, y: int, z: int):
    """(first, second) positions of the double chest at (x, y, z), or None for a single chest.

    ChestBlock.getBlockType: the RIGHT half is FIRST (slots 0-26), the LEFT half SECOND."""
    from .chunk_io import STATE_ID_TO_BLOCK
    state = _read_block(x, y, z)
    if state is None:
        return None
    name, props = STATE_ID_TO_BLOCK.get(state, ("", {}))
    if name not in ("minecraft:chest", "minecraft:trapped_chest"):
        return None
    kind, facing = props.get("type", "single"), props.get("facing", "north")
    if kind == "single" or facing not in _CW:
        return None
    direction = _CW[facing] if kind == "left" else _CCW[facing]
    dx, _, dz = _STEP[direction]
    other = (x + dx, y, z + dz)
    other_name, other_props = STATE_ID_TO_BLOCK.get(_read_block(*other) or 0, ("", {}))
    if other_name != name or other_props.get("facing") != facing or other_props.get("type") == kind \
            or other_props.get("type") == "single":
        return None
    return ((x, y, z), other) if kind == "right" else (other, (x, y, z))


class CompoundItems:
    """The slots of two containers seen as one list (CompoundContainer)."""

    def __init__(self, first: list, second: list):
        self.first = first
        self.second = second

    def __len__(self):
        return len(self.first) + len(self.second)

    def _locate(self, index: int):
        if index < 0:
            index += len(self)
        if index < len(self.first):
            return self.first, index
        if index < len(self):
            return self.second, index - len(self.first)
        raise IndexError(index)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        store, i = self._locate(index)
        return store[i]

    def __setitem__(self, index, value):
        store, i = self._locate(index)
        store[i] = value

    def __iter__(self):
        yield from self.first
        yield from self.second


class CompoundContainer:
    def __init__(self, first_pos, first: ContainerData, second_pos, second: ContainerData):
        self.type = first.type
        self.items = CompoundItems(first.items, second.items)
        self.parts = [(first_pos, first), (second_pos, second)]
        self.positions = (first_pos, second_pos)
        self.viewers = first.viewers | second.viewers

    def owner_of(self, index: int):
        """(position, slot) holding the compound slot ``index``."""
        size = len(self.parts[0][1].items)
        return (self.parts[0][0], index) if index < size else (self.parts[1][0], index - size)


def _workstation_slots() -> dict:
    from .workstations import WORKSTATION_SLOTS
    return WORKSTATION_SLOTS


def is_menu_only(container_type: str) -> bool:
    """Block entities that are not hopper inventories, and the stonecutter / grindstone / smithing
    table menus (no block entity in vanilla): hoppers and comparators do not see them."""
    return container_type in BLOCK_ENTITY_SLOTS or container_type in _workstation_slots()


def container_view(x: int, y: int, z: int):
    """The inventory a player / hopper / comparator sees at a block: double chests are combined."""
    container = container_manager.get_container(x, y, z)
    if container is not None and is_menu_only(container.type):
        return None             # not an inventory for hoppers yet (see world/block_entities.py)
    halves = chest_halves(x, y, z)
    if halves is None:
        if container is not None and not hasattr(container, "positions"):
            container.positions = ((x, y, z),)
        return container
    (p1, p2) = halves
    first = container_manager.get_or_create(*p1, "chest")
    second = container_manager.get_or_create(*p2, "chest")
    return CompoundContainer(p1, first, p2, second)


# --------------------------------------------------
# Block Behavior Implementations
# --------------------------------------------------

class ChestBehavior(BlockBehavior):
    """Chest inventory interaction."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        container_manager.get_or_create(x, y, z, "chest")
        container = container_view(x, y, z)
        from world.cat import sits_on_chest
        if any(sits_on_chest(server, *pos) for pos in getattr(container, "positions", ((x, y, z),))):
            return True
        double = isinstance(container, CompoundContainer)

        from world.inventory import send_open_container, send_container_content
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'

        if double:
            await send_open_container(conn, window_id, "minecraft:generic_9x6", {"translate": "container.chestDouble"})
        else:
            await send_open_container(conn, window_id, "minecraft:generic_9x3", {"translate": "container.chest"})

        # Send container contents: 27 (54) chest slots + 36 player inventory slots
        size = 54 if double else 27
        all_slots = list(container.items) + [None] * (size - len(container.items))
        inv = getattr(conn, 'inventory_obj', None)
        if inv is not None:
            for slot_idx in range(9, 36):
                all_slots.append(inv.get_slot(slot_idx))
            for slot_idx in range(9):
                all_slots.append(inv.get_slot(slot_idx))

        await send_container_content(conn, window_id, all_slots)

        for pos in getattr(container, "positions", ((x, y, z),)):
            before = len(container_manager.get_container(*pos).viewers)
            container_manager.add_viewer(*pos, conn.entity_id)
            _opener_event(server, conn, pos, before, len(container_manager.get_container(*pos).viewers))
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


# --------------------------------------------------
# Brewing (BrewingStandBlockEntity / PotionBrewing)
# --------------------------------------------------
#
# A potion is an item (minecraft:potion / splash_potion / lingering_potion) whose
# nbt "potion" names its effect: "water", "awkward", "healing", "long_swiftness",
# "strong_healing", ... Only the common base-potion mixes are listed here; the
# potion's appearance and effect are not sent to clients or applied yet.

BREW_TIME = 400
BREW_FUEL_PER_POWDER = 20
POTION_ITEMS = {"minecraft:potion": "potion", "minecraft:splash_potion": "splash",
                "minecraft:lingering_potion": "lingering"}
_POTION_OF_KIND = {"potion": "minecraft:potion", "splash": "minecraft:splash_potion",
                   "lingering": "minecraft:lingering_potion"}
_AWKWARD_MIXES = {
    "glistering_melon_slice": "healing", "sugar": "swiftness", "rabbit_foot": "leaping",
    "blaze_powder": "strength", "golden_carrot": "night_vision", "pufferfish": "water_breathing",
    "magma_cream": "fire_resistance", "spider_eye": "poison", "turtle_helmet": "turtle_master",
    "phantom_membrane": "slow_falling", "ghast_tear": "regeneration",
}
_STRONG_OK = {"healing", "swiftness", "leaping", "strength", "poison", "regeneration", "turtle_master"}
_LONG_OK = {"night_vision", "invisibility", "leaping", "fire_resistance", "swiftness", "slowness",
            "water_breathing", "poison", "regeneration", "strength", "weakness", "turtle_master", "slow_falling"}
_CORRUPT = {"swiftness": "slowness", "healing": "harming", "night_vision": "invisibility"}
BREWING_INGREDIENTS = {"minecraft:" + n for n in (
    "nether_wart", "redstone", "glowstone_dust", "fermented_spider_eye", "gunpowder", "dragon_breath", "sugar",
    "rabbit_foot", "glistering_melon_slice", "spider_eye", "pufferfish", "magma_cream", "golden_carrot",
    "blaze_powder", "ghast_tear", "turtle_helmet", "phantom_membrane", "breeze_rod", "slime_block", "cobweb",
    "stone")}


def potion_of(item) -> tuple[str, str] | None:
    """(kind, effect) of a potion item, or None."""
    if item is None or item.is_empty or item.item_id not in POTION_ITEMS:
        return None
    return POTION_ITEMS[item.item_id], str((item.nbt or {}).get("potion", "water"))


def mix_potion(kind: str, effect: str, ingredient: str) -> tuple[str, str] | None:
    """PotionBrewing.mix: the potion that ingredient turns (kind, effect) into, or None."""
    ingredient = ingredient.split(":")[-1]
    if kind == "potion" and effect == "water" and ingredient == "nether_wart":
        return ("potion", "awkward")
    if ingredient == "gunpowder" and kind == "potion":
        return ("splash", effect)
    if ingredient == "dragon_breath" and kind == "splash":
        return ("lingering", effect)
    prefix, base = ("strong_", effect[7:]) if effect.startswith("strong_") else \
        (("long_", effect[5:]) if effect.startswith("long_") else ("", effect))
    if effect == "awkward" and ingredient in _AWKWARD_MIXES:
        return (kind, _AWKWARD_MIXES[ingredient])
    if ingredient == "glowstone_dust" and not prefix and base in _STRONG_OK:
        return (kind, "strong_" + base)
    if ingredient == "redstone" and not prefix and base in _LONG_OK:
        return (kind, "long_" + base)
    if ingredient == "fermented_spider_eye" and base in _CORRUPT:
        return (kind, prefix + _CORRUPT[base])
    return None


def _potion_stack(kind: str, effect: str):
    from .inventory import ItemStack
    return ItemStack(_POTION_OF_KIND[kind], 1, 0, {"potion": effect})


def brewing_mixes(container) -> list:
    """Bottle slots that the ingredient in slot 3 would change now: [(slot, kind, effect)]."""
    ingredient = container.items[3]
    if ingredient is None or ingredient.is_empty:
        return []
    out = []
    for slot in (0, 1, 2):
        potion = potion_of(container.items[slot])
        if potion is None:
            continue
        result = mix_potion(potion[0], potion[1], ingredient.item_id)
        if result is not None:
            out.append((slot, result[0], result[1]))
    return out


def container_may_place(container, slot: int, item_id: str) -> bool:
    """Slot.mayPlace for block container slots that restrict items (by hand or by hopper).
    Shulker boxes: ShulkerBoxSlot / ShulkerBoxBlockEntity.canPlaceItemThroughFace refuse items
    that cannot go inside containers (Item.canFitInsideContainerItems: shulker boxes).
    Beacons: BeaconMenu.PaymentSlot takes beacon_payment_items only."""
    if getattr(container, "type", "") == "shulker_box":
        return not item_id.endswith("shulker_box")
    if getattr(container, "type", "") == "horse":
        from .horse import may_place
        return may_place(container, slot, item_id)
    if getattr(container, "type", "") == "beacon":
        from .beacon import is_payment
        return is_payment(item_id)
    if getattr(container, "type", "") in _workstation_slots():
        from .workstations import may_place
        return may_place(container, slot, item_id)
    if getattr(container, "type", "") == "crafter":
        from .crafter import slot_accepts
        return slot_accepts(container, slot)
    return True


def container_slot_limit(container, slot: int) -> int:
    """Slot.getMaxStackSize: 64 unless the slot holds fewer (BeaconMenu.PaymentSlot: 1)."""
    kind = getattr(container, "type", "")
    return 1 if kind == "beacon" or (kind == "horse" and slot < 2) else 64


def brewing_can_place(container, slot: int, item_id: str) -> bool:
    """BrewingStandBlockEntity.canPlaceItem."""
    if slot == 3:
        return item_id in BREWING_INGREDIENTS
    if slot == 4:
        return item_id == "minecraft:blaze_powder"
    if slot in (0, 1, 2):
        current = container.items[slot]
        return item_id in POTION_ITEMS and (current is None or current.is_empty)
    return False


def brewing_tick(container) -> bool:
    """One game tick of a brewing stand. Returns True when a brew finished."""
    items = container.items
    if container.brew_fuel <= 0 and len(items) > 4 and items[4] is not None and not items[4].is_empty \
            and items[4].item_id == "minecraft:blaze_powder":
        container.brew_fuel = BREW_FUEL_PER_POWDER
        items[4].count -= 1
        if items[4].count <= 0:
            items[4] = None
    mixes = brewing_mixes(container)
    can_brew = bool(mixes)
    finished = False
    if container.brew_time > 0:
        container.brew_time -= 1
        if container.brew_time == 0 and can_brew:
            for slot, kind, effect in mixes:
                items[slot] = _potion_stack(kind, effect)
            items[3].count -= 1
            if items[3].count <= 0:
                items[3] = None
            finished = True
        elif not can_brew:
            container.brew_time = 0
    elif can_brew and container.brew_fuel > 0:
        container.brew_fuel -= 1
        container.brew_time = BREW_TIME
    return finished


def brewing_bottle_state(container, state: int) -> int:
    """has_bottle_0..2 follow the bottle slots."""
    from .rs.core import with_props
    changes = {f"has_bottle_{i}": "true" if container.items[i] is not None and not container.items[i].is_empty
               else "false" for i in range(3)}
    return with_props(state, **changes)


class BrewingStandBehavior(BlockBehavior):
    """Brewing stand window: 3 bottles, ingredient, blaze powder."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        container_manager.get_or_create(x, y, z, "brewing_stand")
        from world.inventory import send_open_container
        from world.inventory_interactions import _sync_open_container
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'
        await send_open_container(conn, window_id, "minecraft:brewing_stand", {"translate": "container.brewing"})
        await _sync_open_container(conn, window_id)
        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


def tick_brewing_stands(server) -> list:
    """Advance every brewing stand one tick; returns (x, y, z, state) for the blocks whose bottles changed."""
    from .editing import get_world_block, set_world_block
    changes = []
    for (x, y, z), container in list(container_manager.containers.items()):
        if container.type != "brewing_stand":
            continue
        brewing_tick(container)
        state = get_world_block(server, x, y, z)
        if state is None:
            continue
        new_state = brewing_bottle_state(container, state)
        if new_state != state:
            set_world_block(server, x, y, z, new_state)
            changes.append((x, y, z, new_state))
    return changes


class CraftingTableBehavior(BlockBehavior):
    """3x3 crafting grid interaction."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.inventory import send_open_container
        from world.inventory_interactions import _sync_open_container
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'crafting'
        conn._crafting_grid = [None] * 9

        await send_open_container(conn, window_id, "minecraft:crafting", {"translate": "container.crafting"})
        await _sync_open_container(conn, window_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class FurnaceBehavior(BlockBehavior):
    """Furnace interface interaction."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        container = container_manager.get_or_create(x, y, z, "furnace")

        from world.inventory import send_open_container, send_container_content
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'

        await send_open_container(conn, window_id, "minecraft:furnace", {"translate": "container.furnace"})

        # Send furnace contents: 3 furnace slots + 36 player inventory slots
        all_slots = list(container.items) + [None] * (3 - len(container.items))
        inv = getattr(conn, 'inventory_obj', None)
        if inv is not None:
            for slot_idx in range(9, 36):
                all_slots.append(inv.get_slot(slot_idx))
            for slot_idx in range(9):
                all_slots.append(inv.get_slot(slot_idx))

        await send_container_content(conn, window_id, all_slots)

        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class BlastFurnaceBehavior(BlockBehavior):
    """Blast furnace (smelts ores 2x faster)."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        container = container_manager.get_or_create(x, y, z, "blast_furnace")

        from world.inventory import send_open_container, send_container_content
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'

        await send_open_container(conn, window_id, "minecraft:blast_furnace", {"translate": "container.blast_furnace"})

        all_slots = list(container.items) + [None] * (3 - len(container.items))
        inv = getattr(conn, 'inventory_obj', None)
        if inv is not None:
            for slot_idx in range(9, 36):
                all_slots.append(inv.get_slot(slot_idx))
            for slot_idx in range(9):
                all_slots.append(inv.get_slot(slot_idx))

        await send_container_content(conn, window_id, all_slots)
        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class AnvilBehavior(BlockBehavior):
    """Anvil: merge an enchanted book (or a matching item) into an item."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.inventory import send_open_container
        from world.enchanting_window import open_window, ANVIL
        container = container_manager.get_or_create(x, y, z, ANVIL)
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'
        await send_open_container(conn, window_id, "minecraft:anvil", {"translate": "container.repair"})
        await open_window(conn, window_id, container, (x, y, z))
        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class EnchantingTableBehavior(BlockBehavior):
    """Enchanting table: an item and lapis lazuli, three enchantment offers."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.inventory import send_open_container
        from world.enchanting_window import open_window, ENCHANT_TABLE
        container = container_manager.get_or_create(x, y, z, ENCHANT_TABLE)
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'
        await send_open_container(conn, window_id, "minecraft:enchantment", {"translate": "container.enchant"})
        await open_window(conn, window_id, container, (x, y, z))
        container_manager.add_viewer(x, y, z, conn.entity_id)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class EnderChestBehavior(BlockBehavior):
    """Open ender chest inventory (per-player)."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.inventory import send_open_container, send_container_content

        inv = getattr(conn, 'inventory_obj', None)
        if inv is None:
            return False

        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'ender_chest'
        _ender_chest_event(server, conn, (x, y, z), True)

        await send_open_container(conn, window_id, "minecraft:generic_9x3", {"translate": "container.enderchest"})

        # Send ender chest contents
        all_slots = list(inv.ender_chest) + [None] * (27 - len(inv.ender_chest))
        # Add player inventory
        for slot_idx in range(9, 36):
            all_slots.append(inv.get_slot(slot_idx))
        for slot_idx in range(9):
            all_slots.append(inv.get_slot(slot_idx))

        await send_container_content(conn, window_id, all_slots)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class ComposterBehavior(BlockBehavior):
    """ComposterBlock.useItemOn / useWithoutItem: compost the held item or take the bone meal out."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.chunk_io import STATE_ID_TO_BLOCK
        from world.composter import compost_chance, insert_item
        from world.editing import get_world_block, set_world_block
        from world.rs.core import with_props
        from handlers.play.blocks import _broadcast_block_change

        state = get_world_block(server, x, y, z)
        if state is None:
            return False
        level = int(STATE_ID_TO_BLOCK.get(state, ("", {}))[1].get("level", 0))
        inv = getattr(conn, "inventory_obj", None)
        held = inv.get_held_item_from_slot(conn.selected_hotbar_slot) if inv is not None else None
        sound = None
        if level == 8:
            new_state = with_props(state, level="0")
            item = server.entity_manager.create_item(x + 0.5, y + 1.01, z + 0.5, "minecraft:bone_meal", 1)
            item.pickup_delay = 10
            from handlers.play.entities import broadcast_entity_spawn
            await broadcast_entity_spawn(server, item)
            sound = "minecraft:block.composter.empty"
        elif level < 7 and held is not None and not held.is_empty and compost_chance(held.item_id) > 0:
            new_level = insert_item(level, held.item_id)
            new_state = with_props(state, level=str(new_level))
            sound = "minecraft:block.composter.fill_success" if new_level > level else "minecraft:block.composter.fill"
            if conn.gamemode != "creative":
                held.count -= 1
                if held.count <= 0:
                    inv.set_slot(conn.selected_hotbar_slot, None)
                conn.inventory_state_id = getattr(conn, "inventory_state_id", 0) + 1
                from world.inventory import send_inventory_sync
                await send_inventory_sync(conn)
        else:
            return False
        if new_state != state:
            set_world_block(server, x, y, z, new_state)        # the redstone engine schedules 7 -> 8
            await _broadcast_block_change(server, x, y, z, new_state)
            from world.vibrations import post_at_block
            post_at_block(server, "block_change", (x, y, z), conn, new_state)
        if sound and hasattr(server, "play_sound"):
            await server.play_sound((x, y, z), sound)
        return True

    @staticmethod
    def is_interactive() -> bool:
        return True



def _block_set_sound(name: str, kind: str) -> str | None:
    """BlockSetType / WoodType open sound prefix for a door, trapdoor or fence gate
    (minecraft:block.<prefix>.open / .close); None when the block is not opened by hand."""
    short = name.split(":")[-1]
    if kind in ("door", "trapdoor"):
        if short.startswith("iron_"):
            return None                       # BlockSetType.IRON: canOpenByHand = false
        if "copper" in short:
            return f"copper_{kind}"
        wood = "cherry_wood" if short.startswith("cherry") else "bamboo_wood" if short.startswith("bamboo") \
            else "nether_wood" if short.startswith(("crimson", "warped")) else "wooden"
        return f"{wood}_{kind}"
    if short.startswith("cherry"):
        return "cherry_wood_fence_gate"
    if short.startswith("bamboo"):
        return "bamboo_wood_fence_gate"
    if short.startswith(("crimson", "warped")):
        return "nether_wood_fence_gate"
    return "fence_gate"


async def _play_toggle_sound(server, pos, prefix: str, opened: bool) -> None:
    if hasattr(server, "play_sound"):
        import random as _random
        await server.play_sound(pos, f"minecraft:block.{prefix}." + ("open" if opened else "close"),
                                1.0, _random.random() * 0.1 + 0.9, 4)


def _toggle_event(server, conn, pos, opened: bool) -> None:
    from world.vibrations import post_at_block
    post_at_block(server, "block_open" if opened else "block_close", pos, conn)


class DoorBehavior(BlockBehavior):
    """Toggle door open/closed state."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.editing import get_world_block, set_world_block
        from handlers.play.blocks import _broadcast_block_change
        from world.chunk_io import BLOCK_KEY_TO_STATE_ID, STATE_ID_TO_BLOCK

        current_state = get_world_block(server, x, y, z)
        if current_state is None:
            return False

        block_name, props = STATE_ID_TO_BLOCK.get(current_state, ("minecraft:oak_door", {}))
        if "open" not in props and "half" not in props:
            return False
        sound = _block_set_sound(block_name, "door")
        if sound is None:
            return False                      # iron door: InteractionResult.PASS (the held item is used)

        # Toggle the 'open' property
        new_props = dict(props)
        is_open = new_props.get("open", "false") == "true"
        new_props["open"] = "false" if is_open else "true"

        # Look up the new state ID
        new_key = (block_name, tuple(sorted(new_props.items())))
        new_state = BLOCK_KEY_TO_STATE_ID.get(new_key)
        if new_state is None:
            # Try default
            new_state = BLOCK_KEY_TO_STATE_ID.get((block_name, tuple()))
        if new_state is not None:
            set_world_block(server, x, y, z, new_state)
            await _broadcast_block_change(server, x, y, z, new_state)

            # Also toggle the other half of the door
            other_y = y + 1 if props.get("half", "lower") == "lower" else y - 1
            other_state = get_world_block(server, x, other_y, z)
            if other_state is not None:
                other_name, other_props = STATE_ID_TO_BLOCK.get(other_state, (None, {}))
                if other_name == block_name:
                    other_new_props = dict(other_props)
                    other_new_props["open"] = "false" if is_open else "true"
                    other_key = (other_name, tuple(sorted(other_new_props.items())))
                    other_new_state = BLOCK_KEY_TO_STATE_ID.get(other_key)
                    if other_new_state is not None:
                        set_world_block(server, x, other_y, z, other_new_state)
                        await _broadcast_block_change(server, x, other_y, z, other_new_state)
            await _play_toggle_sound(server, (x, y, z), sound, not is_open)
            _toggle_event(server, conn, (x, y, z), not is_open)

        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class TrapdoorBehavior(BlockBehavior):
    """Toggle trapdoor open/closed state."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.editing import get_world_block, set_world_block
        from handlers.play.blocks import _broadcast_block_change
        from world.chunk_io import BLOCK_KEY_TO_STATE_ID, STATE_ID_TO_BLOCK

        current_state = get_world_block(server, x, y, z)
        if current_state is None:
            return False

        block_name, props = STATE_ID_TO_BLOCK.get(current_state, ("minecraft:oak_trapdoor", {}))
        sound = _block_set_sound(block_name, "trapdoor")
        if sound is None:
            return False                      # iron trapdoor: InteractionResult.PASS

        new_props = dict(props)
        is_open = new_props.get("open", "false") == "true"
        new_props["open"] = "false" if is_open else "true"

        new_key = (block_name, tuple(sorted(new_props.items())))
        new_state = BLOCK_KEY_TO_STATE_ID.get(new_key)
        if new_state is not None:
            set_world_block(server, x, y, z, new_state)
            await _broadcast_block_change(server, x, y, z, new_state)
            await _play_toggle_sound(server, (x, y, z), sound, not is_open)
            _toggle_event(server, conn, (x, y, z), not is_open)

        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class FenceGateBehavior(BlockBehavior):
    """Toggle fence gate open/closed state."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.editing import get_world_block, set_world_block
        from handlers.play.blocks import _broadcast_block_change
        from world.chunk_io import BLOCK_KEY_TO_STATE_ID, STATE_ID_TO_BLOCK

        current_state = get_world_block(server, x, y, z)
        if current_state is None:
            return False

        block_name, props = STATE_ID_TO_BLOCK.get(current_state, ("minecraft:oak_fence_gate", {}))

        new_props = dict(props)
        is_open = new_props.get("open", "false") == "true"
        new_props["open"] = "false" if is_open else "true"
        if not is_open:
            # FenceGateBlock.useWithoutItem: opened from behind, the gate turns to swing away
            from world.placement import horizontal_direction
            looking = horizontal_direction(getattr(conn, "yaw", 0.0))
            opposite = {"north": "south", "south": "north", "east": "west", "west": "east"}
            if new_props.get("facing") == opposite[looking]:
                new_props["facing"] = looking

        new_key = (block_name, tuple(sorted(new_props.items())))
        new_state = BLOCK_KEY_TO_STATE_ID.get(new_key)
        if new_state is not None:
            set_world_block(server, x, y, z, new_state)
            await _broadcast_block_change(server, x, y, z, new_state)
            await _play_toggle_sound(server, (x, y, z), _block_set_sound(block_name, "fence_gate"), not is_open)
            _toggle_event(server, conn, (x, y, z), not is_open)

        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class BedBehavior(BlockBehavior):
    """Set respawn point and skip night."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        # Set personal spawn point
        conn.personal_spawn = (x, y, z)

        # Check if all players are in bed (simplified: just set time to day)
        from handlers.play.chat import send_system_message
        await send_system_message(conn, "[PyMC] 出生点已设置！")

        # Skip to day if all players are in bed
        players = server.get_online_players()
        all_in_bed = True
        for player in players:
            if player.gamemode not in ("creative", "spectator"):
                all_in_bed = False
                break

        if all_in_bed or len(players) <= 1:
            # Skip to day
            server.world_time = 0
            from handlers.play.join import _send_time_update
            for player in players:
                await _send_time_update(player, server)

        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class SignBehavior(BlockBehavior):
    """Signs and hanging signs: SignBlock.useItemOn / useWithoutItem (world/block_entity_behaviors.py)."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from .block_entity_behaviors import SIGN
        return await SIGN.on_use(conn, server, x, y, z, face, hand)

    @staticmethod
    def is_interactive() -> bool:
        return True


class CakeBehavior(BlockBehavior):
    """Consume one slice, reduce bite count."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        from world.editing import get_world_block, set_world_block
        from handlers.play.blocks import _broadcast_block_change
        from world.chunk_io import BLOCK_KEY_TO_STATE_ID, STATE_ID_TO_BLOCK

        current_state = get_world_block(server, x, y, z)
        if current_state is None:
            return False

        block_name, props = STATE_ID_TO_BLOCK.get(current_state, ("minecraft:cake", {}))
        if block_name != "minecraft:cake":
            return False

        bites = int(props.get("bites", "0"))
        new_bites = bites + 1

        # CakeBlock.eat
        from world.food import can_eat, feed
        if not can_eat(conn):
            return False
        feed(conn, 2, 0.4)
        from handlers.play.join import _send_update_health
        await _send_update_health(conn)

        from world.vibrations import post_at_block
        post_at_block(server, "eat", (x, y, z), conn)
        if new_bites >= 7:
            # All slices consumed - remove cake
            from world.blocks import AIR
            set_world_block(server, x, y, z, AIR)
            await _broadcast_block_change(server, x, y, z, AIR)
            post_at_block(server, "block_destroy", (x, y, z), conn)
        else:
            # Update bite count
            new_props = dict(props)
            new_props["bites"] = str(new_bites)
            new_key = (block_name, tuple(sorted(new_props.items())))
            new_state = BLOCK_KEY_TO_STATE_ID.get(new_key)
            if new_state is not None:
                set_world_block(server, x, y, z, new_state)
                await _broadcast_block_change(server, x, y, z, new_state)

        return True

    @staticmethod
    def is_interactive() -> bool:
        return True


class FarmlandBehavior(BlockBehavior):
    """Trample farmland if player jumps on it."""

    @staticmethod
    async def on_step_on(conn, server, x: int, y: int, z: int) -> None:
        # Farmland trampling: if player jumps (not on ground) and lands on farmland,
        # it may turn to dirt
        if not conn.on_ground and conn.gamemode not in ("creative", "spectator"):
            if random.random() < 0.6:  # 60% chance to trample
                from world.editing import set_world_block
                from handlers.play.blocks import _broadcast_block_change
                from world.blocks import DIRT
                set_world_block(server, x, y, z, DIRT)
                await _broadcast_block_change(server, x, y, z, DIRT)


class TNTBehavior(BlockBehavior):
    """TNT - ignites on use with flint and steel, or on redstone signal."""

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int,
                     face: int, hand: int) -> bool:
        # Check if player is holding flint and steel
        inv = getattr(conn, 'inventory_obj', None)
        if inv is None:
            return False

        held = inv.get_held_item()
        if held is None or held.item_id != "minecraft:flint_and_steel":
            return False

        # Ignite TNT
        await TNTBehavior._ignite(server, x, y, z, conn)

        # Damage flint and steel
        held.damage += 1
        if held.damage >= 64:  # Simplified durability
            inv.set_slot(inv.held_slot, None)

        return True

    @staticmethod
    async def on_projectile_hit(conn, server, x: int, y: int, z: int) -> None:
        """Fire arrows can ignite TNT."""
        await TNTBehavior._ignite(server, x, y, z)

    @staticmethod
    async def _ignite(server, x: int, y: int, z: int, igniter=None):
        """Ignite TNT - replace with air and simulate explosion."""
        from world.editing import set_world_block
        from handlers.play.blocks import _broadcast_block_change
        from world.blocks import AIR

        # Remove the TNT block and spawn primed TNT (80-tick fuse, like vanilla)
        set_world_block(server, x, y, z, AIR)
        await _broadcast_block_change(server, x, y, z, AIR)
        server.entity_manager.create_tnt(x + 0.5, y, z + 0.5)
        from world.vibrations import post_at_block
        post_at_block(server, "prime_fuse", (x, y, z), igniter)

    @staticmethod
    def is_interactive() -> bool:
        return True


class NoteBlockBehavior(BlockBehavior):
    """Note block - cycle note pitch on use, play on redstone activation."""

    # Note block state tracking: position -> note (0-24)
    _note_states: dict[tuple[int, int, int], int] = {}

    @staticmethod
    async def on_use(conn, server, x: int, y: int, z: int) -> bool:
        """Right-click cycles the note pitch up by one."""
        current_note = NoteBlockBehavior._note_states.get((x, y, z), 0)
        new_note = (current_note + 1) % 25
        NoteBlockBehavior._note_states[(x, y, z)] = new_note

        # Play the note
        await NoteBlockBehavior._play_note(server, x, y, z, new_note)
        return True

    @staticmethod
    async def _play_note(server, x: int, y: int, z: int, note: int):
        """Play a note block sound at the given position."""
        # Note 0-24 maps to F#3-F#5. Instrument depends on the block below.
        instrument = NoteBlockBehavior._get_instrument(server, x, y, z)

        try:
            from protocol.data_types import (
                write_double, write_float, write_int, write_varint,
            )
            from protocol.packet_map import CLIENTBOUND_PACKETS

            # Registry IDs for the vanilla 1.21 sound event registry.
            sound_ids = {
                "harp": 1163, "basedrum": 1157, "snare": 1166,
                "hat": 1164, "bass": 1158, "flute": 1161,
                "bell": 1159, "guitar": 1162, "chime": 1160,
                "xylophone": 1171, "iron_xylophone": 1172,
                "cow_bell": 1173, "didgeridoo": 1174, "bit": 1175,
                "banjo": 1176, "pling": 1165,
            }
            sound_id = sound_ids.get(instrument, 1163)

            # Sound Effect packet (0x68 in 1.21.1):
            #   sound_event VarInt, category VarInt, x/y/z i32 * 8,
            #   volume f32, pitch f32, seed f64.
            payload = bytearray()
            payload.extend(write_varint(sound_id))
            payload.extend(write_varint(2))  # SoundCategory::Records
            payload.extend(write_int(int(x * 8)))
            payload.extend(write_int(int(y * 8)))
            payload.extend(write_int(int(z * 8)))
            payload.extend(write_float(3.0))  # Note block volume
            payload.extend(write_float(0.5 * (2.0 ** (note / 12.0))))
            payload.extend(write_double(0.0))  # seed

            for player in server.get_online_players():
                version_packets = CLIENTBOUND_PACKETS.get(
                    getattr(player, "protocol_version", 767), {}
                )
                version_pid = version_packets.get("sound_effect")
                if version_pid is None:
                    # Older protocol mappings do not include this packet;
                    # skipping the note sound is safer than sending the
                    # native-version packet to a differently-shaped client.
                    continue
                await player.send_packet(version_pid, bytes(payload))
        except Exception as e:
            logger.warning(f"Failed to play note block sound: {e}")

    @staticmethod
    def _get_instrument(server, x: int, y: int, z: int) -> str:
        """Determine the instrument based on the block below the note block."""
        from world.editing import get_world_block
        below = get_world_block(server, x, y - 1, z)
        if below is None:
            return "harp"

        block_name, _ = STATE_ID_TO_BLOCK.get(below, ("minecraft:air", {}))

        instrument_map = {
            "minecraft:oak_planks": "bass", "minecraft:spruce_planks": "bass",
            "minecraft:birch_planks": "bass", "minecraft:jungle_planks": "bass",
            "minecraft:acacia_planks": "bass", "minecraft:dark_oak_planks": "bass",
            "minecraft:mangrove_planks": "bass", "minecraft:bamboo_planks": "bass",
            "minecraft:sand": "snare", "minecraft:gravel": "snare",
            "minecraft:soul_sand": "snare",
            "minecraft:glass": "hat", "minecraft:white_stained_glass": "hat",
            "minecraft:stone": "basedrum", "minecraft:cobblestone": "basedrum",
            "minecraft:obsidian": "basedrum",
            "minecraft:gold_block": "bell",
            "minecraft:clay": "flute",
            "minecraft:packed_ice": "chime",
            "minecraft:bone_block": "xylophone",
            "minecraft:iron_block": "iron_xylophone",
            "minecraft:soul_sand": "cow_bell",
            "minecraft:pumpkin": "didgeridoo",
            "minecraft:emerald_block": "bit",
            "minecraft:hay_block": "banjo",
            "minecraft:glowstone": "pling",
        }
        return instrument_map.get(block_name, "harp")

    @staticmethod
    def is_interactive() -> bool:
        return True


class WaterBehavior(BlockBehavior):
    """Water block behavior (non-solid, passable)."""

    @staticmethod
    def is_solid() -> bool:
        return False

    @staticmethod
    def is_transparent() -> bool:
        return True

    @staticmethod
    def get_hardness() -> float:
        return 100.0  # Can't really mine water


class LavaBehavior(BlockBehavior):
    """Lava block behavior (non-solid, passable, damaging)."""

    @staticmethod
    def is_solid() -> bool:
        return False

    @staticmethod
    def is_transparent() -> bool:
        return True

    @staticmethod
    def get_hardness() -> float:
        return 100.0


# --------------------------------------------------
# Block Behavior Registry
# --------------------------------------------------

# --------------------------------------------------
# Container menus: barrel, shulker boxes, hopper, dispenser, dropper
# --------------------------------------------------

def _container_sound_pitch() -> float:
    import random as _random
    return _random.random() * 0.1 + 0.9          # level.random.nextFloat() * 0.1F + 0.9F


def _opener_event(server, conn, pos, before: int, after: int) -> None:
    """container_open for the first viewer and container_close for the last one
    (ContainerOpenersCounter of chests and barrels, ShulkerBoxBlockEntity)."""
    from world.chunk_io import STATE_ID_TO_BLOCK
    from world.editing import get_world_block
    if (before == 0) == (after == 0) or getattr(server, "world_storage", None) is None:
        return
    name = STATE_ID_TO_BLOCK.get(get_world_block(server, *pos) or 0, ("", {}))[0]
    if name in ("minecraft:chest", "minecraft:trapped_chest", "minecraft:barrel") or name.endswith("shulker_box"):
        from world.vibrations import post_at_block
        post_at_block(server, "container_open" if after else "container_close", pos, conn)


def _ender_chest_event(server, conn, pos, opened: bool) -> None:
    """EnderChestBlockEntity's ContainerOpenersCounter: only the first / last player at this chest."""
    getter = getattr(server, "get_online_players", None)
    others = any(p is not conn and getattr(p, "_open_container_type", None) == "ender_chest"
                 and getattr(p, "_open_window_id", None) is not None
                 and getattr(p, "_open_container_pos", None) == pos for p in (getter() if getter else ()))
    if not others:
        from world.vibrations import post_at_block
        post_at_block(server, "container_open" if opened else "container_close", pos, conn)


class ContainerMenuBehavior(BlockBehavior):
    """BaseContainerBlockEntity.createMenu: the block's slots and the player's 36, in vanilla order."""

    def __init__(self, container_type: str, menu: str, title: str):
        self.container_type = container_type
        self.menu = menu
        self.title = title

    def can_open(self, server, x: int, y: int, z: int) -> bool:
        return True

    async def on_use(self, conn, server, x: int, y: int, z: int, face: int, hand: int) -> bool:
        if getattr(conn, "gamemode", "survival") == "spectator" or not self.can_open(server, x, y, z):
            return True                     # InteractionResult.CONSUME: no menu, no placement
        container = container_manager.get_or_create(x, y, z, self.container_type)
        from world.inventory import send_open_container, send_container_content
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = 'block'
        await send_open_container(conn, window_id, self.menu, {"translate": self.title})
        slots = list(container.items)
        inv = getattr(conn, 'inventory_obj', None)
        if inv is not None:
            slots.extend(inv.get_slot(i) for i in range(9, 36))
            slots.extend(inv.get_slot(i) for i in range(9))
        await send_container_content(conn, window_id, slots)
        before = len(container.viewers)
        container_manager.add_viewer(x, y, z, conn.entity_id)
        if len(container.viewers) != before:
            await self.viewers_changed(server, x, y, z, before, len(container.viewers))
            _opener_event(server, conn, (x, y, z), before, len(container.viewers))
        return True

    async def viewers_changed(self, server, x: int, y: int, z: int, before: int, after: int) -> None:
        """startOpen / stopOpen (ContainerOpenersCounter)."""

    def is_interactive(self) -> bool:
        return True


class BarrelBehavior(ContainerMenuBehavior):
    """BarrelBlockEntity openersCounter: open=true and a sound for the first viewer, the reverse for the last."""

    def __init__(self):
        super().__init__("barrel", "minecraft:generic_9x3", "container.barrel")

    async def viewers_changed(self, server, x, y, z, before, after):
        if (before == 0) == (after == 0):
            return
        from world.editing import get_world_block, set_world_block
        from world.placement import with_props
        from handlers.play.blocks import _broadcast_block_change
        state = get_world_block(server, x, y, z)
        if state is None:
            return
        opened = after > 0
        new_state = with_props(state, open=str(opened).lower())
        if new_state != state:
            set_world_block(server, x, y, z, new_state)
            await _broadcast_block_change(server, x, y, z, new_state)
        if hasattr(server, "play_sound"):
            await server.play_sound((x, y, z), "minecraft:block.barrel." + ("open" if opened else "close"),
                                    0.5, _container_sound_pitch(), 1)


class ShulkerBoxBehavior(ContainerMenuBehavior):
    """ShulkerBoxBlock.useWithoutItem / ShulkerBoxBlockEntity.startOpen, stopOpen."""

    def __init__(self):
        super().__init__("shulker_box", "minecraft:shulker_box", "container.shulkerBox")

    def can_open(self, server, x, y, z) -> bool:
        # canOpen: the lid's half-block box in front must be free. Approximation: the block
        # in front has no collision box (a block with any collision box counts as blocking).
        from world.editing import get_world_block
        from world.block_shapes import no_collision_states
        from world.chunk_io import STATE_ID_TO_BLOCK
        state = get_world_block(server, x, y, z)
        facing = STATE_ID_TO_BLOCK.get(state or 0, ("", {}))[1].get("facing", "up")
        dx, dy, dz = {"up": (0, 1, 0), "down": (0, -1, 0), "north": (0, 0, -1), "south": (0, 0, 1),
                      "west": (-1, 0, 0), "east": (1, 0, 0)}[facing]
        front = get_world_block(server, x + dx, y + dy, z + dz)
        return not front or front in no_collision_states()

    async def viewers_changed(self, server, x, y, z, before, after):
        from world.editing import get_world_block
        from world.chunk_io import STATE_ID_TO_BLOCK
        state = get_world_block(server, x, y, z)
        name = STATE_ID_TO_BLOCK.get(state or 0, ("minecraft:shulker_box", {}))[0]
        if hasattr(server, "_send_block_action"):
            await server._send_block_action((x, y, z), name, 1, after)
        if hasattr(server, "play_sound") and (before == 0) != (after == 0):
            await server.play_sound((x, y, z), "minecraft:block.shulker_box." + ("open" if after else "close"),
                                    0.5, _container_sound_pitch(), 1)


async def close_block_menu(conn, server) -> None:
    """The player stops viewing the block container they have open (menu closed or player left)."""
    pos = getattr(conn, '_open_container_pos', None)
    if pos is not None and server is not None and getattr(conn, '_open_container_type', None) == 'ender_chest':
        _ender_chest_event(server, conn, tuple(pos), False)
    if pos is None or getattr(conn, '_open_container_type', 'block') != 'block':
        return
    view = container_view(*pos)
    for part in getattr(view, "positions", (pos,)):
        container = container_manager.get_container(*part)
        if container is None:
            continue
        before = len(container.viewers)
        container_manager.remove_viewer(*part, conn.entity_id)
        if len(container.viewers) == before or server is None:
            continue
        from world.editing import get_world_block
        from world.chunk_io import STATE_ID_TO_BLOCK
        name = STATE_ID_TO_BLOCK.get(get_world_block(server, *part) or 0, ("", {}))[0]
        behavior = BLOCK_BEHAVIORS.get(name)
        if isinstance(behavior, ContainerMenuBehavior):
            await behavior.viewers_changed(server, *part, before, len(container.viewers))
        _opener_event(server, conn, part, before, len(container.viewers))


BLOCK_BEHAVIORS: dict[str, BlockBehavior] = {
    # Chests
    "minecraft:chest": ChestBehavior(),
    "minecraft:trapped_chest": ChestBehavior(),
    # Crafting
    "minecraft:crafting_table": CraftingTableBehavior(),
    "minecraft:composter": ComposterBehavior(),
    "minecraft:brewing_stand": BrewingStandBehavior(),
    # Furnaces
    "minecraft:furnace": FurnaceBehavior(),
    "minecraft:blast_furnace": BlastFurnaceBehavior(),
    "minecraft:smoker": FurnaceBehavior(),
    # Anvil
    "minecraft:anvil": AnvilBehavior(),
    "minecraft:chipped_anvil": AnvilBehavior(),
    "minecraft:damaged_anvil": AnvilBehavior(),
    # Enchanting
    "minecraft:enchanting_table": EnchantingTableBehavior(),
    # Ender chest
    "minecraft:ender_chest": EnderChestBehavior(),
    # Other containers
    "minecraft:barrel": BarrelBehavior(),
    "minecraft:hopper": ContainerMenuBehavior("hopper", "minecraft:hopper", "container.hopper"),
    "minecraft:dispenser": ContainerMenuBehavior("dispenser", "minecraft:generic_3x3", "container.dispenser"),
    "minecraft:dropper": ContainerMenuBehavior("dropper", "minecraft:generic_3x3", "container.dropper"),
    # Doors
    "minecraft:oak_door": DoorBehavior(),
    "minecraft:spruce_door": DoorBehavior(),
    "minecraft:birch_door": DoorBehavior(),
    "minecraft:jungle_door": DoorBehavior(),
    "minecraft:acacia_door": DoorBehavior(),
    "minecraft:dark_oak_door": DoorBehavior(),
    "minecraft:mangrove_door": DoorBehavior(),
    "minecraft:bamboo_door": DoorBehavior(),
    "minecraft:crimson_door": DoorBehavior(),
    "minecraft:warped_door": DoorBehavior(),
    "minecraft:iron_door": DoorBehavior(),
    # Trapdoors
    "minecraft:oak_trapdoor": TrapdoorBehavior(),
    "minecraft:spruce_trapdoor": TrapdoorBehavior(),
    "minecraft:birch_trapdoor": TrapdoorBehavior(),
    "minecraft:jungle_trapdoor": TrapdoorBehavior(),
    "minecraft:acacia_trapdoor": TrapdoorBehavior(),
    "minecraft:dark_oak_trapdoor": TrapdoorBehavior(),
    "minecraft:mangrove_trapdoor": TrapdoorBehavior(),
    "minecraft:bamboo_trapdoor": TrapdoorBehavior(),
    "minecraft:crimson_trapdoor": TrapdoorBehavior(),
    "minecraft:warped_trapdoor": TrapdoorBehavior(),
    "minecraft:iron_trapdoor": TrapdoorBehavior(),
    # Fence Gates
    "minecraft:oak_fence_gate": FenceGateBehavior(),
    "minecraft:spruce_fence_gate": FenceGateBehavior(),
    "minecraft:birch_fence_gate": FenceGateBehavior(),
    "minecraft:jungle_fence_gate": FenceGateBehavior(),
    "minecraft:acacia_fence_gate": FenceGateBehavior(),
    "minecraft:dark_oak_fence_gate": FenceGateBehavior(),
    "minecraft:mangrove_fence_gate": FenceGateBehavior(),
    "minecraft:bamboo_fence_gate": FenceGateBehavior(),
    "minecraft:crimson_fence_gate": FenceGateBehavior(),
    "minecraft:warped_fence_gate": FenceGateBehavior(),
    # Beds
    "minecraft:white_bed": BedBehavior(),
    "minecraft:orange_bed": BedBehavior(),
    "minecraft:magenta_bed": BedBehavior(),
    "minecraft:light_blue_bed": BedBehavior(),
    "minecraft:yellow_bed": BedBehavior(),
    "minecraft:lime_bed": BedBehavior(),
    "minecraft:pink_bed": BedBehavior(),
    "minecraft:gray_bed": BedBehavior(),
    "minecraft:light_gray_bed": BedBehavior(),
    "minecraft:cyan_bed": BedBehavior(),
    "minecraft:purple_bed": BedBehavior(),
    "minecraft:blue_bed": BedBehavior(),
    "minecraft:brown_bed": BedBehavior(),
    "minecraft:green_bed": BedBehavior(),
    "minecraft:red_bed": BedBehavior(),
    "minecraft:black_bed": BedBehavior(),
    # Signs
    "minecraft:oak_sign": SignBehavior(),
    "minecraft:spruce_sign": SignBehavior(),
    "minecraft:birch_sign": SignBehavior(),
    "minecraft:jungle_sign": SignBehavior(),
    "minecraft:acacia_sign": SignBehavior(),
    "minecraft:dark_oak_sign": SignBehavior(),
    "minecraft:mangrove_sign": SignBehavior(),
    "minecraft:bamboo_sign": SignBehavior(),
    "minecraft:crimson_sign": SignBehavior(),
    "minecraft:warped_sign": SignBehavior(),
    "minecraft:oak_wall_sign": SignBehavior(),
    "minecraft:spruce_wall_sign": SignBehavior(),
    "minecraft:birch_wall_sign": SignBehavior(),
    "minecraft:jungle_wall_sign": SignBehavior(),
    "minecraft:acacia_wall_sign": SignBehavior(),
    "minecraft:dark_oak_wall_sign": SignBehavior(),
    "minecraft:mangrove_wall_sign": SignBehavior(),
    "minecraft:bamboo_wall_sign": SignBehavior(),
    "minecraft:crimson_wall_sign": SignBehavior(),
    "minecraft:warped_wall_sign": SignBehavior(),
    # Cake
    "minecraft:cake": CakeBehavior(),
    # Farmland
    "minecraft:farmland": FarmlandBehavior(),
    # TNT
    "minecraft:tnt": TNTBehavior(),
    # Note Block
    "minecraft:note_block": NoteBlockBehavior(),
    # Jukebox
    # Fluids
    "minecraft:water": WaterBehavior(),
    "minecraft:lava": LavaBehavior(),
    # Lever / buttons (handled by redstone engine)
    "minecraft:lever": BlockBehavior(),
    "minecraft:stone_button": BlockBehavior(),
    "minecraft:oak_button": BlockBehavior(),
}


_SHULKER = ShulkerBoxBehavior()
BLOCK_BEHAVIORS.update({"minecraft:" + (color + "_" if color else "") + "shulker_box": _SHULKER for color in (
    "", "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray",
    "cyan", "purple", "blue", "brown", "green", "red", "black")})


from .simple_interactions import register as _register_simple  # noqa: E402
_register_simple(BLOCK_BEHAVIORS)
from .workstations import register as _register_workstations  # noqa: E402
_register_workstations(BLOCK_BEHAVIORS)
from .block_entity_behaviors import register as _register_block_entities  # noqa: E402
_register_block_entities(BLOCK_BEHAVIORS)
from .lectern import register as _register_lectern  # noqa: E402
_register_lectern(BLOCK_BEHAVIORS)
from .crafter import register as _register_crafter  # noqa: E402
_register_crafter(BLOCK_BEHAVIORS)
from .random_ticks import register as _register_random_ticks  # noqa: E402
_register_random_ticks(BLOCK_BEHAVIORS)
from .daylight_detector import register as _register_daylight_detector  # noqa: E402
_register_daylight_detector(BLOCK_BEHAVIORS)

_BY_SUFFIX = (("_trapdoor", TrapdoorBehavior()), ("_door", DoorBehavior()),
              ("_fence_gate", FenceGateBehavior()), ("_sign", SignBehavior()))


def get_block_behavior(block_name: str) -> BlockBehavior | None:
    """Get the behavior for a block, or None if no special behavior. Every door, trapdoor,
    fence gate and sign variant (cherry, copper, hanging signs...) is covered by its suffix."""
    behavior = BLOCK_BEHAVIORS.get(block_name)
    if behavior is None:
        for suffix, shared in _BY_SUFFIX:
            if block_name.endswith(suffix):
                return shared
    return behavior


