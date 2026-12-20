#!/usr/bin/env python3
"""
Generate world/data/recipes.json: the vanilla Minecraft 1.21.1 crafting
recipes with every item tag resolved to concrete items.

Source: misode/mcmeta, branch ``1.21.1-summary`` (the vanilla data pack
recipes and item tags, one JSON file each).

    python3 tools/gen_recipe_data.py [cache_dir]

Output format (every ingredient is a list of concrete items):
    {"shaped":       [{"id", "group", "category", "show_notification",
                       "pattern": [...], "key": {char: [items]}, "result": [item, count]}],
     "shapeless":    [{"id", "group", "category", "ingredients": [[items], ...], "result": [item, count]}],
     "cooking":      [{"id", "type", "group", "category", "ingredient", "result",
                       "experience", "cookingtime"}],      # smelting, blasting, smoking, campfire_cooking
     "stonecutting": [{"id", "group", "ingredient", "result"}],
     "smithing_transform": [{"id", "template", "base", "addition", "result"}],
     "smithing_trim":      [{"id", "template", "base", "addition"}],
     "special":      [{"id", "type", "category"}]}        # crafting_special_* and crafting_decorated_pot
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = "https://raw.githubusercontent.com/misode/mcmeta/1.21.1-summary/data/"
FILES = {"recipes": "recipe/data.min.json", "tags": "tag/item/data.min.json"}


def fetch(cache: Path, name: str) -> dict:
    path = cache / f"{name}.json"
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(SUMMARY + FILES[name], timeout=120) as response:
            path.write_bytes(response.read())
    return json.loads(path.read_text(encoding="utf-8"))


def ns(name: str) -> str:
    return name if ":" in name else "minecraft:" + name


class Tags:
    def __init__(self, raw: dict):
        self.raw = {ns(k): v for k, v in raw.items()}
        self.cache: dict[str, list[str]] = {}

    def items(self, tag: str, seen: frozenset = frozenset()) -> list[str]:
        tag = ns(tag)
        if tag in self.cache:
            return self.cache[tag]
        out: list[str] = []
        for value in self.raw.get(tag, {}).get("values", []):
            if isinstance(value, dict):
                value = value.get("id", "")
            if value.startswith("#"):
                if value[1:] not in seen:
                    out.extend(self.items(value[1:], seen | {tag}))
            else:
                out.append(ns(value))
        self.cache[tag] = list(dict.fromkeys(out))
        return self.cache[tag]


def ingredient(value, tags: Tags) -> list[str]:
    """An ingredient (item, tag, or a list of either) -> concrete item ids."""
    if isinstance(value, list):
        out: list[str] = []
        for part in value:
            out.extend(ingredient(part, tags))
        return list(dict.fromkeys(out))
    if isinstance(value, str):
        return tags.items(value[1:]) if value.startswith("#") else [ns(value)]
    if "item" in value:
        return [ns(value["item"])]
    if "tag" in value:
        return tags.items(value["tag"])
    return []


def result_of(recipe: dict):
    result = recipe["result"]
    if isinstance(result, str):
        return [ns(result), 1]
    return [ns(result.get("id") or result.get("item")), int(result.get("count", 1))]


# AbstractCookingRecipe.Serializer defaults (RecipeSerializer registrations in 1.21.1)
COOKING_TIMES = {"smelting": 200, "blasting": 100, "smoking": 100, "campfire_cooking": 100}


def main():
    cache = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "recipe-cache"
    recipes = fetch(cache, "recipes")
    tags = Tags(fetch(cache, "tags"))
    shaped, shapeless, cooking, stonecutting, transform, trim, special = [], [], [], [], [], [], []
    for rid, recipe in sorted(recipes.items()):
        kind = recipe.get("type", "").removeprefix("minecraft:")
        base = {"id": ns(rid)}
        if kind == "crafting_shaped":
            key = {ch: ingredient(v, tags) for ch, v in recipe["key"].items()}
            if any(not items for items in key.values()):
                continue
            shaped.append({**base, "group": recipe.get("group", ""), "category": recipe.get("category", "misc"),
                           "show_notification": recipe.get("show_notification", True),
                           "pattern": recipe["pattern"], "key": key, "result": result_of(recipe)})
        elif kind == "crafting_shapeless":
            ingredients = [ingredient(v, tags) for v in recipe["ingredients"]]
            if not ingredients or any(not items for items in ingredients):
                continue
            shapeless.append({**base, "group": recipe.get("group", ""), "category": recipe.get("category", "misc"),
                              "ingredients": ingredients, "result": result_of(recipe)})
        elif kind in COOKING_TIMES:
            cooking.append({**base, "type": kind, "group": recipe.get("group", ""),
                            "category": recipe.get("category", "misc"),
                            "ingredient": ingredient(recipe["ingredient"], tags), "result": result_of(recipe),
                            "experience": float(recipe.get("experience", 0.0)),
                            "cookingtime": int(recipe.get("cookingtime", COOKING_TIMES[kind]))})
        elif kind == "stonecutting":
            stonecutting.append({**base, "group": recipe.get("group", ""),
                                 "ingredient": ingredient(recipe["ingredient"], tags), "result": result_of(recipe)})
        elif kind == "smithing_transform":
            transform.append({**base, **{part: ingredient(recipe[part], tags)
                                         for part in ("template", "base", "addition")},
                              "result": result_of(recipe)})
        elif kind == "smithing_trim":
            trim.append({**base, **{part: ingredient(recipe[part], tags) for part in ("template", "base", "addition")}})
        elif kind.startswith("crafting_special_") or kind == "crafting_decorated_pot":
            special.append({**base, "type": kind, "category": recipe.get("category", "misc")})
        else:
            raise SystemExit(f"unknown recipe type {kind} ({rid})")
    out = {"version": "1.21.1", "shaped": shaped, "shapeless": shapeless, "cooking": cooking,
           "stonecutting": stonecutting, "smithing_transform": transform, "smithing_trim": trim,
           "special": special}
    target = ROOT / "world" / "data" / "recipes.json"
    target.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {target} ({target.stat().st_size // 1024} KiB): "
          + ", ".join(f"{len(v)} {k}" for k, v in out.items() if isinstance(v, list)))


if __name__ == "__main__":
    main()
