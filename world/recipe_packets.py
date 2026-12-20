"""
Update Recipes (ClientboundUpdateRecipesPacket, 1.21.1 "declare_recipes"): every recipe of
world/data/recipes.json, so the client's recipe manager knows them. The client needs them for the
stonecutter's list, the recipe book and the smithing table's result preview.

Layout (checked against the decompiled 1.21.1 server):
    VarInt count, then per recipe RecipeHolder.STREAM_CODEC:
        Identifier id, VarInt serializer (recipe_serializer registry), serializer data
    Ingredient = VarInt n + n Slots (count 1); ItemStack = Slot.
    crafting_shaped:      group, category, width, height, width*height ingredients (row-major),
                          result, show_notification       (ShapedRecipe.Serializer / ShapedRecipePattern)
    crafting_shapeless:   group, category, VarInt n + ingredients, result
    smelting/blasting/smoking/campfire_cooking: group, category, ingredient, result, float xp, VarInt time
    stonecutting:         group, ingredient, result
    smithing_transform:   template, base, addition, result
    smithing_trim:        template, base, addition
    crafting_special_* / crafting_decorated_pot: category
"""

from __future__ import annotations

from protocol.data_types import write_boolean, write_float, write_string, write_varint

# recipe_serializer registry ids, from the 1.21.1 data generator's reports/registries.json
# (PrismarineJS 1.21.1 still lists the removed banneraddpattern serializer and is off by one from 11)
SERIALIZER_IDS = {
    "crafting_shaped": 0, "crafting_shapeless": 1, "crafting_special_armordye": 2,
    "crafting_special_bookcloning": 3, "crafting_special_mapcloning": 4, "crafting_special_mapextending": 5,
    "crafting_special_firework_rocket": 6, "crafting_special_firework_star": 7,
    "crafting_special_firework_star_fade": 8, "crafting_special_tippedarrow": 9,
    "crafting_special_bannerduplicate": 10, "crafting_special_shielddecoration": 11,
    "crafting_special_shulkerboxcoloring": 12, "crafting_special_suspiciousstew": 13,
    "crafting_special_repairitem": 14, "smelting": 15, "blasting": 16, "smoking": 17,
    "campfire_cooking": 18, "stonecutting": 19, "smithing_transform": 20, "smithing_trim": 21,
    "crafting_decorated_pot": 22,
}
CRAFTING_CATEGORIES = {"building": 0, "redstone": 1, "equipment": 2, "misc": 3}   # CraftingBookCategory
COOKING_CATEGORIES = {"food": 0, "blocks": 1, "misc": 2}                           # CookingBookCategory


def _ingredient(items) -> bytes:
    from .inventory import ItemStack, encode_slot_entry, is_known_item
    known = [item for item in (items or ()) if is_known_item(item)]
    return write_varint(len(known)) + b"".join(encode_slot_entry(ItemStack(item, 1)) for item in known)


def _result(result) -> bytes:
    from .inventory import ItemStack, encode_slot_entry
    return encode_slot_entry(ItemStack(result[0], int(result[1])))


def _shaped(recipe: dict) -> bytes:
    pattern = recipe["pattern"]
    width, height = len(pattern[0]), len(pattern)
    out = write_string(recipe.get("group", "")) + write_varint(CRAFTING_CATEGORIES.get(recipe.get("category"), 3))
    out += write_varint(width) + write_varint(height)
    for row in pattern:
        for ch in row.ljust(width):
            out += _ingredient(None if ch == " " else recipe["key"].get(ch))
    return out + _result(recipe["result"]) + write_boolean(recipe.get("show_notification", True))


def encode_recipe(kind: str, recipe: dict) -> bytes:
    """One RecipeHolder."""
    out = write_string(recipe["id"]) + write_varint(SERIALIZER_IDS[kind])
    if kind == "crafting_shaped":
        return out + _shaped(recipe)
    if kind == "crafting_shapeless":
        out += write_string(recipe.get("group", "")) + write_varint(CRAFTING_CATEGORIES.get(recipe.get("category"), 3))
        out += write_varint(len(recipe["ingredients"])) + b"".join(_ingredient(i) for i in recipe["ingredients"])
        return out + _result(recipe["result"])
    if kind in ("smelting", "blasting", "smoking", "campfire_cooking"):
        out += write_string(recipe.get("group", "")) + write_varint(COOKING_CATEGORIES.get(recipe.get("category"), 2))
        out += _ingredient(recipe["ingredient"]) + _result(recipe["result"])
        return out + write_float(float(recipe["experience"])) + write_varint(int(recipe["cookingtime"]))
    if kind == "stonecutting":
        return out + write_string(recipe.get("group", "")) + _ingredient(recipe["ingredient"]) + _result(recipe["result"])
    if kind in ("smithing_transform", "smithing_trim"):
        out += b"".join(_ingredient(recipe[part]) for part in ("template", "base", "addition"))
        return out + (_result(recipe["result"]) if kind == "smithing_transform" else b"")
    return out + write_varint(CRAFTING_CATEGORIES.get(recipe.get("category"), 3))      # special recipes


def all_recipes() -> list[tuple[str, dict]]:
    """(serializer, recipe) for every recipe in world/data/recipes.json."""
    from .crafting import vanilla_recipes
    data = vanilla_recipes.data
    out = [("crafting_shaped", r) for r in data.get("shaped", [])]
    out += [("crafting_shapeless", r) for r in data.get("shapeless", [])]
    out += [(r["type"], r) for r in data.get("cooking", [])]
    out += [("stonecutting", r) for r in data.get("stonecutting", [])]
    out += [("smithing_transform", r) for r in data.get("smithing_transform", [])]
    out += [("smithing_trim", r) for r in data.get("smithing_trim", [])]
    out += [(r["type"], r) for r in data.get("special", [])]
    return [(kind, r) for kind, r in out if kind in SERIALIZER_IDS]


_PAYLOAD: list = []


def update_recipes_payload() -> bytes:
    """The packet body (built once: it is the same for every player)."""
    if not _PAYLOAD:
        recipes = all_recipes()
        _PAYLOAD.append(write_varint(len(recipes)) + b"".join(encode_recipe(k, r) for k, r in recipes))
    return _PAYLOAD[0]


async def send_update_recipes(conn) -> None:
    from protocol.packet_map import get_clientbound_packet
    if getattr(conn, "protocol_version", 767) != 767:
        return
    pid = get_clientbound_packet(767, "declare_recipes")
    if pid is not None:
        await conn.send_packet(pid, update_recipes_payload())
