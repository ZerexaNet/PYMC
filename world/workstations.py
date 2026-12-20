"""
Stonecutter, grindstone and smithing table (block audit 1f-1).

Each is a menu with input slots and one result slot, like the anvil: the inputs live in a
ContainerData at the block (types "stonecutter", "grindstone", "smithing_table", the result in the
last slot), are given back when the menu closes, and are hidden from hoppers. Checked against the
decompiled 1.21.1 StonecutterMenu, GrindstoneMenu, SmithingMenu / ItemCombinerMenu and the
smithing recipes.

Window slots: inputs, result, then the player's main inventory (9-35) and hotbar (0-8).
"""

from __future__ import annotations

import math
import random

from .inventory import ItemStack

STONECUTTER = "stonecutter"
GRINDSTONE = "grindstone"
SMITHING = "smithing_table"

# container type -> (slot count with the result, menu type, title)
MENUS = {
    STONECUTTER: (2, "minecraft:stonecutter", "container.stonecutter"),
    GRINDSTONE: (3, "minecraft:grindstone", "container.grindstone_title"),
    SMITHING: (4, "minecraft:smithing", "container.upgrade"),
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
    for slot in range(3):
        stack = container.items[slot]
        if not _empty(stack):
            stack.count -= 1
            if stack.count <= 0:
                container.items[slot] = None
    _events(container).append(("level_event", LEVEL_EVENT_SMITHING_USE))


# ---------------------------------------------------------------- the menu

def may_place(container, slot: int, item_id: str) -> bool:
    kind = container.type
    if slot == result_slot(kind):
        return False
    if kind == GRINDSTONE:
        return grindstone_accepts(ItemStack(item_id, 1))
    if kind == SMITHING:
        return smithing_accepts(slot, item_id)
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
    return {}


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
    {STONECUTTER: _take_stonecutter, GRINDSTONE: _take_grindstone, SMITHING: _take_smithing}[container.type](
        conn, container)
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
    """StonecutterBlock / GrindstoneBlock / SmithingTableBlock.useWithoutItem: open the menu."""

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
