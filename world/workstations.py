"""
Stonecutter, grindstone and smithing table (block audit 1f-1), loom and cartography table (1f-2).

Each is a menu with input slots and one result slot, like the anvil: the inputs live in a
ContainerData at the block (types "stonecutter", "grindstone", "smithing_table", the result in the
last slot), are given back when the menu closes, and are hidden from hoppers. Checked against the
decompiled 1.21.1 StonecutterMenu, GrindstoneMenu, SmithingMenu / ItemCombinerMenu, LoomMenu,
CartographyTableMenu and the smithing recipes.

Window slots: inputs, result, then the player's main inventory (9-35) and hotbar (0-8).
"""

from __future__ import annotations

import math
import random

from .inventory import ItemStack

STONECUTTER = "stonecutter"
GRINDSTONE = "grindstone"
SMITHING = "smithing_table"
LOOM = "loom"
CARTOGRAPHY = "cartography_table"

# container type -> (slot count with the result, menu type, title)
MENUS = {
    STONECUTTER: (2, "minecraft:stonecutter", "container.stonecutter"),
    GRINDSTONE: (3, "minecraft:grindstone", "container.grindstone_title"),
    SMITHING: (4, "minecraft:smithing", "container.upgrade"),
    LOOM: (4, "minecraft:loom", "container.loom"),
    CARTOGRAPHY: (3, "minecraft:cartography_table", "container.cartography_table"),
}
WORKSTATION_SLOTS = {kind: size for kind, (size, _, _) in MENUS.items()}

LEVEL_EVENT_GRINDSTONE_USE = 1042      # LevelEvent.SOUND_GRINDSTONE_USED
LEVEL_EVENT_SMITHING_USE = 1044        # LevelEvent.SOUND_SMITHING_TABLE_USED


def is_workstation(container) -> bool:
    return getattr(container, "type", None) in MENUS


def result_slot(kind: str) -> int | None:
    return WORKSTATION_SLOTS[kind] - 1 if kind in WORKSTATION_SLOTS else None


def _empty(stack) -> bool:
    return stack is None or stack.is_empty


def _events(container) -> list:
    """What taking a result did, played by the async caller (sounds, level events, experience)."""
    if not hasattr(container, "menu_events"):
        container.menu_events = []
    return container.menu_events


# ---------------------------------------------------------------- stonecutter

def _description_id(item_id: str) -> str:
    """Item.getDescriptionId: block items use their block's id."""
    from .chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    name = item_id.split(":", 1)[-1]
    kind = "block" if item_id in BLOCK_NAME_TO_DEFAULT_STATE else "item"
    return f"{kind}.minecraft.{name}"


def stonecutter_recipes(item_id: str) -> list:
    """RecipeManager.getRecipesFor(STONECUTTING): sorted by the result's description id, the order
    the client lists them in (the recipe button ids index this list)."""
    from .crafting import vanilla_recipes
    return sorted(vanilla_recipes.stonecutting_recipes(item_id), key=lambda r: _description_id(r["result"][0]))


def _refresh_stonecutter(container) -> dict:
    stack = container.items[0]
    item_id = None if _empty(stack) else stack.item_id
    if item_id != getattr(container, "menu_input", None):
        # StonecutterMenu.slotsChanged: a different item resets the list and the selection
        container.menu_input = item_id
        container.menu_recipes = stonecutter_recipes(item_id) if item_id else []
        container.menu_selected = -1
    recipes = getattr(container, "menu_recipes", [])
    selected = getattr(container, "menu_selected", -1)
    if item_id and 0 <= selected < len(recipes):
        result_id, count = recipes[selected]["result"]
        container.items[1] = ItemStack(result_id, count)
    else:
        container.items[1] = None
    return {0: selected}


def select_recipe(container, button: int) -> bool:
    """StonecutterMenu.clickMenuButton."""
    recipes = getattr(container, "menu_recipes", [])
    if not 0 <= button < len(recipes):
        return False
    container.menu_selected = button
    return True


def _take_stonecutter(conn, container) -> None:
    stack = container.items[0]
    if not _empty(stack):
        stack.count -= 1
        if stack.count <= 0:
            container.items[0] = None
    _events(container).append(("sound", "minecraft:ui.stonecutter.take_result"))


# ---------------------------------------------------------------- grindstone

def _enchant_key(stack) -> str:
    from .enchanting import is_book
    return "stored_enchantments" if stack.item_id == "minecraft:enchanted_book" or is_book(stack.item_id) \
        else "enchantments"


def _enchants(stack) -> dict:
    """EnchantmentHelper.getEnchantmentsForCrafting."""
    return dict((stack.nbt or {}).get(_enchant_key(stack)) or {})


def _has_enchants(stack) -> bool:
    nbt = stack.nbt or {}
    return bool(nbt.get("enchantments")) or bool(nbt.get("stored_enchantments"))


def _is_curse(name: str) -> bool:
    from .enchanting import enchantment
    entry = enchantment(name)
    return bool(entry and entry.get("curse"))


def grindstone_accepts(stack) -> bool:
    """GrindstoneMenu input slots: a damageable item or anything enchanted."""
    return stack.max_durability > 0 or _has_enchants(stack)


def _remove_non_curses(stack) -> ItemStack:
    """GrindstoneMenu.removeNonCursesFrom."""
    key = _enchant_key(stack)
    curses = {name: level for name, level in _enchants(stack).items() if _is_curse(name)}
    nbt = dict(stack.nbt or {})
    if curses:
        nbt[key] = curses
    else:
        nbt.pop(key, None)
    item_id = stack.item_id
    if item_id == "minecraft:enchanted_book" and not curses:
        item_id = "minecraft:book"
    cost = 0
    for _ in range(len(curses)):
        cost = min(cost * 2 + 1, 2 ** 31 - 1)       # AnvilMenu.calculateIncreasedRepairCost
    nbt["repair_cost"] = cost
    if not cost:
        nbt.pop("repair_cost")
    return ItemStack(item_id, stack.count, stack.damage, nbt)


def _merge(first, second):
    """GrindstoneMenu.mergeItems."""
    if first.item_id != second.item_id:
        return None
    max_damage = max(first.max_durability, second.max_durability)
    durability = (first.max_durability - first.damage) + (second.max_durability - second.damage)
    repaired = durability + max_damage * 5 // 100
    count = 1
    if first.max_durability <= 0:
        if first.max_stack_size < 2 or not first.can_stack_with(second):
            return None
        count = 2
    result = first.copy()
    result.count = count
    if first.max_durability > 0:
        result.damage = max(max_damage - repaired, 0)
    # mergeEnchantsFrom: the second item's enchantments, curses only where the first has none
    key = _enchant_key(result)
    merged = _enchants(result)
    for name, level in _enchants(second).items():
        if not _is_curse(name) or merged.get(name, 0) == 0:
            merged[name] = level
    if merged:
        result.nbt = dict(result.nbt or {}, **{key: merged})
    return _remove_non_curses(result)


def grindstone_result(first, second):
    """GrindstoneMenu.computeResult."""
    if _empty(first) and _empty(second):
        return None
    if (not _empty(first) and first.count > 1) or (not _empty(second) and second.count > 1):
        return None
    if _empty(first) or _empty(second):
        stack = second if _empty(first) else first
        return _remove_non_curses(stack.copy()) if _has_enchants(stack) else None
    return _merge(first, second)


def grindstone_experience(container) -> int:
    """The result slot's getExperienceAmount: half the inputs' non-curse enchantment min costs, plus random."""
    from .enchanting import enchantment, level_cost
    total = 0
    for stack in container.items[:2]:
        if _empty(stack):
            continue
        for name, level in _enchants(stack).items():
            entry = enchantment(name)
            if entry is not None and not entry.get("curse"):
                total += level_cost(entry, int(level), "min_cost")
    if total <= 0:
        return 0
    half = math.ceil(total / 2)
    return half + random.randrange(half)


def _take_grindstone(conn, container) -> None:
    events = _events(container)
    xp = grindstone_experience(container)
    if xp > 0:
        events.append(("xp", xp))
    events.append(("level_event", LEVEL_EVENT_GRINDSTONE_USE))
    container.items[0] = None
    container.items[1] = None


# ---------------------------------------------------------------- smithing table

def _smithing_recipes() -> list:
    from .crafting import vanilla_recipes
    return [("transform", r) for r in vanilla_recipes.smithing_transform] + \
           [("trim", r) for r in vanilla_recipes.smithing_trim]


def smithing_accepts(slot: int, item_id: str) -> bool:
    """SmithingMenu slot definitions: the template / base / addition of any smithing recipe."""
    part = ("template", "base", "addition")[slot]
    return any(item_id in recipe[part] for _, recipe in _smithing_recipes())


def _trim_entry(registry: str, field: str, item_id: str) -> str | None:
    """TrimMaterials.getFromIngredient / TrimPatterns.getFromTemplate (the synchronised registries)."""
    from protocol.gamedata import load_data
    for name, entry in load_data("registries_767.json")[registry].items():
        if entry.get("value", {}).get(field, {}).get("value") == item_id:
            return name
    return None


def smithing_result(template, base, addition):
    """SmithingMenu.createResult: the first matching recipe's assemble."""
    if _empty(template) or _empty(base) or _empty(addition):
        return None
    for kind, recipe in _smithing_recipes():
        if template.item_id not in recipe["template"] or base.item_id not in recipe["base"] \
                or addition.item_id not in recipe["addition"]:
            continue
        if kind == "transform":
            # SmithingTransformRecipe.assemble: base.transmuteCopy(result) keeps every component
            result_id, count = recipe["result"]
            return ItemStack(result_id, count, base.damage, dict(base.nbt or {}))
        material = _trim_entry("minecraft:trim_material", "ingredient", addition.item_id)
        pattern = _trim_entry("minecraft:trim_pattern", "template_item", template.item_id)
        if material is None or pattern is None:
            return None
        trim = {"material": material, "pattern": pattern}
        if (base.nbt or {}).get("trim") == trim:
            return None                                  # the same trim again: no result
        return ItemStack(base.item_id, 1, base.damage, dict(base.nbt or {}, trim=trim))
    return None


def _take_smithing(conn, container) -> None:
    template, _, addition = container.items[:3]
    for kind, recipe in _smithing_recipes():
        if kind == "trim" and not _empty(template) and template.item_id in recipe["template"] \
                and not _empty(addition) and addition.item_id in recipe["addition"]:
            from .advancement_triggers import fire
            fire(conn, "recipe_crafted", recipe=recipe["id"] if ":" in recipe["id"] else "minecraft:" + recipe["id"])
            break
    for slot in range(3):
        stack = container.items[slot]
        if not _empty(stack):
            stack.count -= 1
            if stack.count <= 0:
                container.items[slot] = None
    _events(container).append(("level_event", LEVEL_EVENT_SMITHING_USE))


# ---------------------------------------------------------------- loom

DYE_COLORS = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray",
              "cyan", "purple", "blue", "brown", "green", "red", "black")     # DyeColor ids 0-15
MAX_BANNER_LAYERS = 6                                                       # LoomMenu: no result past 6 layers


def _short(item_id: str) -> str:
    return item_id.split(":", 1)[-1]


def is_banner(item_id: str) -> bool:
    """BannerItem: the sixteen <colour>_banner items."""
    name = _short(item_id)
    return name.endswith("_banner") and name[:-len("_banner")] in DYE_COLORS


def dye_color(item_id: str) -> str | None:
    """DyeItem.getDyeColor."""
    name = _short(item_id)
    if name.endswith("_dye") and name[:-len("_dye")] in DYE_COLORS:
        return name[:-len("_dye")]
    return None


def pattern_item_tag(item_id: str) -> str | None:
    """BannerPatternItem.getBannerPattern: <name>_banner_pattern -> #minecraft:pattern_item/<name>."""
    name = _short(item_id)
    if not name.endswith("_banner_pattern"):
        return None
    tag = "minecraft:pattern_item/" + name[:-len("_banner_pattern")]
    return tag if tag in _pattern_tags() else None


def _pattern_tags() -> dict:
    """The banner_pattern tags, in the order the Update Tags packet sends them (the client builds the
    same list, and the button ids index it)."""
    from protocol.gamedata import load_data, registry_index
    index = registry_index("minecraft:banner_pattern")
    return {tag: [v for v in values if v in index]
            for tag, values in load_data("tags_767.json")["minecraft:banner_pattern"].items()}


def loom_patterns(pattern_stack) -> list:
    """LoomMenu.getSelectablePatterns: #no_item_required without a pattern item, else its tag."""
    if _empty(pattern_stack):
        return list(_pattern_tags().get("minecraft:no_item_required", []))
    tag = pattern_item_tag(pattern_stack.item_id)
    return list(_pattern_tags().get(tag, [])) if tag else []


def banner_layers(stack) -> list:
    return list((stack.nbt or {}).get("banner_patterns") or [])


def _refresh_loom(container) -> dict:
    """LoomMenu.slotsChanged."""
    banner, dye, pattern = container.items[0], container.items[1], container.items[2]
    old = getattr(container, "menu_patterns", [])
    selected = getattr(container, "menu_selected", -1)
    if _empty(banner) or _empty(dye):
        container.menu_patterns = []
        container.menu_selected = -1
        container.items[3] = None
        return {0: -1}
    patterns = loom_patterns(pattern)
    container.menu_patterns = patterns
    if len(patterns) == 1:
        choice = patterns[0]
        container.menu_selected = 0
    elif not 0 <= selected < len(old):
        choice = None
        container.menu_selected = -1
    else:
        choice = old[selected] if old[selected] in patterns else None
        container.menu_selected = patterns.index(choice) if choice is not None else -1
    if choice is not None and len(banner_layers(banner)) >= MAX_BANNER_LAYERS:
        choice = None
        container.menu_selected = -1
    if choice is None:
        container.items[3] = None
    else:
        # setupResultSlot: one banner with a new top layer of the dye's colour
        result = banner.copy()
        result.count = 1
        layers = banner_layers(banner) + [{"pattern": choice, "color": dye_color(dye.item_id) or "white"}]
        result.nbt = dict(banner.nbt or {}, banner_patterns=layers)
        container.items[3] = result
    return {0: container.menu_selected}


def select_pattern(container, button: int) -> bool:
    """LoomMenu.clickMenuButton (the result follows on the refresh after it)."""
    patterns = getattr(container, "menu_patterns", [])
    if not 0 <= button < len(patterns):
        return False
    container.menu_selected = button
    return True


def _take_loom(conn, container) -> None:
    for slot in (0, 1):                     # the pattern item is not used up
        stack = container.items[slot]
        if not _empty(stack):
            stack.count -= 1
            if stack.count <= 0:
                container.items[slot] = None
    if _empty(container.items[0]) or _empty(container.items[1]):
        container.menu_selected = -1
    _events(container).append(("sound", "minecraft:ui.loom.take_result"))


# ---------------------------------------------------------------- cartography table

CARTOGRAPHY_ADDITIONS = ("minecraft:paper", "minecraft:map", "minecraft:glass_pane")
MAX_MAP_SCALE = 4

# map id -> {"scale": 0-4, "locked": bool}: the MapItemSavedData a map system keeps. PyMC has none yet,
# so this stays empty and, as in vanilla for a map without saved data, the table shows no result.
MAP_DATA: dict[int, dict] = {}


def _map_data(stack):
    """MapItem.getSavedData."""
    map_id = (stack.nbt or {}).get("map_id")
    return MAP_DATA.get(map_id) if map_id is not None else None


def cartography_result(map_stack, addition):
    """CartographyTableMenu.setupResultSlot."""
    data = _map_data(map_stack)
    if data is None:
        return None
    locked = bool(data.get("locked"))
    if addition.item_id == "minecraft:paper" and not locked and int(data.get("scale", 0)) < MAX_MAP_SCALE:
        result = map_stack.copy()
        result.count = 1
        result.nbt = dict(map_stack.nbt or {}, map_post_processing="scale")
        return result
    if addition.item_id == "minecraft:glass_pane" and not locked:
        result = map_stack.copy()
        result.count = 1
        result.nbt = dict(map_stack.nbt or {}, map_post_processing="lock")
        return result
    if addition.item_id == "minecraft:map":
        result = map_stack.copy()
        result.count = 2
        return result
    return None


def _refresh_cartography(container) -> dict:
    """CartographyTableMenu.slotsChanged."""
    map_stack, addition = container.items[0], container.items[1]
    if _empty(map_stack) or _empty(addition):
        container.items[2] = None
    else:
        container.items[2] = cartography_result(map_stack, addition)
    return {}


def _take_cartography(conn, container) -> None:
    for slot in (0, 1):
        stack = container.items[slot]
        if not _empty(stack):
            stack.count -= 1
            if stack.count <= 0:
                container.items[slot] = None
    _events(container).append(("sound", "minecraft:ui.cartography_table.take_result"))


# ---------------------------------------------------------------- the menu

def may_place(container, slot: int, item_id: str) -> bool:
    kind = container.type
    if slot == result_slot(kind):
        return False
    if kind == GRINDSTONE:
        return grindstone_accepts(ItemStack(item_id, 1))
    if kind == SMITHING:
        return smithing_accepts(slot, item_id)
    if kind == LOOM:
        # LoomMenu slots: a banner, a dye, a banner pattern
        return (is_banner, lambda i: dye_color(i) is not None, lambda i: pattern_item_tag(i) is not None)[slot](
            item_id)
    if kind == CARTOGRAPHY:
        return item_id == "minecraft:filled_map" if slot == 0 else item_id in CARTOGRAPHY_ADDITIONS
    return True


def may_place_stack(container, slot: int, stack) -> bool:
    if container.type == GRINDSTONE and slot != result_slot(GRINDSTONE):
        return grindstone_accepts(stack)
    return may_place(container, slot, stack.item_id)


def refresh(container) -> dict:
    """Recompute the result slot; returns the menu's data slots."""
    kind = container.type
    if kind == STONECUTTER:
        return _refresh_stonecutter(container)
    if kind == GRINDSTONE:
        container.items[2] = grindstone_result(container.items[0], container.items[1])
    elif kind == SMITHING:
        container.items[3] = smithing_result(*container.items[:3])
    elif kind == LOOM:
        return _refresh_loom(container)
    elif kind == CARTOGRAPHY:
        return _refresh_cartography(container)
    return {}


def select_button(container, button: int) -> bool:
    """clickMenuButton: the stonecutter's recipe or the loom's pattern."""
    if container.type == STONECUTTER:
        return select_recipe(container, button)
    if container.type == LOOM:
        return select_pattern(container, button)
    return False


def current_result(container):
    stack = container.items[result_slot(container.type)]
    return None if _empty(stack) else stack


def take_result(conn, container):
    """The result was taken (Slot.onTake): spend the inputs, then recompute."""
    stack = current_result(container)
    if stack is None:
        return None
    taken = stack.copy()
    container.items[result_slot(container.type)] = None
    {STONECUTTER: _take_stonecutter, GRINDSTONE: _take_grindstone, SMITHING: _take_smithing,
     LOOM: _take_loom, CARTOGRAPHY: _take_cartography}[container.type](conn, container)
    refresh(container)
    return taken


def quick_move_slots(container, item) -> list[int] | None:
    """Where a shift-clicked player stack goes (quickMoveStack): input slots, or None for
    inventory <-> hotbar."""
    kind = container.type
    if kind == STONECUTTER:
        return [0] if stonecutter_recipes(item.item_id) else None
    if kind == GRINDSTONE:
        if not _empty(container.items[0]) and not _empty(container.items[1]):
            return None
        return [0, 1]
    if kind == SMITHING:
        # ItemCombinerMenu: the first recipe part the item fits whose slot is empty, then onwards
        for _, recipe in _smithing_recipes():
            for slot, part in enumerate(("template", "base", "addition")):
                if item.item_id in recipe[part] and _empty(container.items[slot]):
                    return list(range(slot, 3))
        return None
    if kind == LOOM:
        # LoomMenu.quickMoveStack: a banner, dye or pattern to its slot (and nowhere else if it is full)
        for slot in range(3):
            if may_place(container, slot, item.item_id):
                return [slot]
        return None
    if kind == CARTOGRAPHY:
        if item.item_id == "minecraft:filled_map":
            return [0]
        return [1] if item.item_id in CARTOGRAPHY_ADDITIONS else None
    return None


def return_inputs(conn, container) -> list:
    """AbstractContainerMenu.clearContainer on close: the inputs go back to the player.
    Returns the stacks that did not fit (the caller drops them)."""
    leftovers = []
    size = WORKSTATION_SLOTS[container.type]
    for slot in range(size):
        stack = container.items[slot]
        container.items[slot] = None
        if slot == size - 1 or _empty(stack) or conn.inventory_obj is None:
            continue
        left = conn.inventory_obj.add_item(stack)
        if left > 0:
            extra = stack.copy()
            extra.count = left
            leftovers.append(extra)
    if container.type == STONECUTTER:
        container.menu_input = None
        container.menu_recipes = []
        container.menu_selected = -1
    elif container.type == LOOM:
        container.menu_patterns = []
        container.menu_selected = -1
    return leftovers


async def play_events(conn, server, container, pos) -> None:
    """Sounds, level events and experience from results taken in this click."""
    events = getattr(container, "menu_events", None)
    if not events:
        return
    container.menu_events = []
    played_sound = False
    x, y, z = pos
    for event in events:
        if event[0] == "sound" and not played_sound:
            played_sound = True            # the stonecutter plays it once per tick, however many it cut
            if server is not None and hasattr(server, "play_sound"):
                await server.play_sound(pos, event[1], 1.0, 1.0, 4)
        elif event[0] == "level_event" and server is not None:
            from handlers.play.blocks import _broadcast_world_event
            await _broadcast_world_event(server, event[1], x, y, z, 0)
        elif event[0] == "xp" and server is not None and getattr(server, "entity_manager", None) is not None:
            create = getattr(server.entity_manager, "create_experience_orb", None)
            if create is not None:
                create(x + 0.5, y + 0.5, z + 0.5, event[1])


class WorkstationBehavior:
    """StonecutterBlock / GrindstoneBlock / SmithingTableBlock / LoomBlock / CartographyTableBlock
    .useWithoutItem: open the menu."""

    def __init__(self, kind: str):
        self.kind = kind

    async def on_use(self, conn, server, x, y, z, face, hand) -> bool:
        from .block_behavior import container_manager
        from .enchanting_window import send_properties
        from .inventory import send_open_container
        from .inventory_interactions import _sync_open_container
        if conn.gamemode == "spectator":
            return True
        container = container_manager.get_or_create(x, y, z, self.kind)
        window_id = container_manager.allocate_window_id()
        conn._open_window_id = window_id
        conn._open_container_pos = (x, y, z)
        conn._open_container_type = "block"
        _, menu, title = MENUS[self.kind]
        await send_open_container(conn, window_id, menu, {"translate": title})
        props = refresh(container)
        if props:
            await send_properties(conn, window_id, props)
        await _sync_open_container(conn, window_id)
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


def register(behaviors: dict) -> None:
    behaviors["minecraft:stonecutter"] = WorkstationBehavior(STONECUTTER)
    behaviors["minecraft:grindstone"] = WorkstationBehavior(GRINDSTONE)
    behaviors["minecraft:smithing_table"] = WorkstationBehavior(SMITHING)
    behaviors["minecraft:loom"] = WorkstationBehavior(LOOM)
    behaviors["minecraft:cartography_table"] = WorkstationBehavior(CARTOGRAPHY)
