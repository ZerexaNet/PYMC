"""
Vanilla block placement (Block.getStateForPlacement) for the common
orientable blocks: facing from the player's view, attachment faces, slab and
stair halves, log axes, wall torches, doors, beds, waterlogging, and the
items whose block has a different name (redstone -> redstone_wire, ...).
"""

from __future__ import annotations

import math

from .chunk_io import BLOCK_KEY_TO_STATE_ID, BLOCK_NAME_TO_DEFAULT_STATE, STATE_ID_TO_BLOCK

# protocol face index -> (dx, dy, dz) and name
FACES = {0: (0, -1, 0), 1: (0, 1, 0), 2: (0, 0, -1), 3: (0, 0, 1), 4: (-1, 0, 0), 5: (1, 0, 0)}
FACE_NAMES = {0: "down", 1: "up", 2: "north", 3: "south", 4: "west", 5: "east"}
OPPOSITE = {"down": "up", "up": "down", "north": "south", "south": "north", "west": "east", "east": "west"}
CLOCKWISE = {"north": "east", "east": "south", "south": "west", "west": "north"}
DIR_VECTORS = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1),
               "west": (-1, 0, 0), "east": (1, 0, 0)}

# items whose placed block has another name
ITEM_TO_BLOCK = {
    "minecraft:redstone": "minecraft:redstone_wire",
    "minecraft:string": "minecraft:tripwire",
    "minecraft:wheat_seeds": "minecraft:wheat",
    "minecraft:carrot": "minecraft:carrots",
    "minecraft:potato": "minecraft:potatoes",
    "minecraft:beetroot_seeds": "minecraft:beetroots",
    "minecraft:melon_seeds": "minecraft:melon_stem",
    "minecraft:pumpkin_seeds": "minecraft:pumpkin_stem",
    "minecraft:sweet_berries": "minecraft:sweet_berry_bush",
    "minecraft:glow_berries": "minecraft:cave_vines",
    "minecraft:cocoa_beans": "minecraft:cocoa",
    "minecraft:torchflower_seeds": "minecraft:torchflower_crop",
    "minecraft:pitcher_pod": "minecraft:pitcher_crop",
}

WALL_VARIANTS = {
    "minecraft:torch": "minecraft:wall_torch",
    "minecraft:soul_torch": "minecraft:soul_wall_torch",
    "minecraft:redstone_torch": "minecraft:redstone_wall_torch",
}

LOOK_OPPOSITE_FACING = ("piston", "sticky_piston", "dispenser", "dropper", "barrel",
                        "command_block", "chain_command_block", "repeating_command_block", "crafter")
CLICKED_FACE_FACING = ("end_rod", "lightning_rod", "amethyst_cluster", "large_amethyst_bud",
                       "medium_amethyst_bud", "small_amethyst_bud", "shulker_box")
SAME_AS_PLAYER = ("_stairs", "_door", "_fence_gate", "_bed")
TALL_PLANTS = ("tall_grass", "large_fern", "sunflower", "lilac", "rose_bush", "peony", "pitcher_plant",
               "small_dripleaf")


def horizontal_direction(yaw: float) -> str:
    """Direction.fromYRot: the horizontal direction the player faces."""
    return ("south", "west", "north", "east")[math.floor(yaw / 90.0 + 0.5) & 3]


def nearest_looking_direction(yaw: float, pitch: float) -> str:
    y, p = math.radians(yaw), math.radians(pitch)
    view = (-math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p))
    return max(DIR_VECTORS, key=lambda d: sum(a * b for a, b in zip(view, DIR_VECTORS[d])))


def looking_directions(yaw: float, pitch: float) -> list[str]:
    """BlockPlaceContext.getNearestLookingDirections: all six, nearest to the view first."""
    y, p = math.radians(yaw), math.radians(pitch)
    view = (-math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p))
    return sorted(DIR_VECTORS, key=lambda d: -sum(a * b for a, b in zip(view, DIR_VECTORS[d])))


def sign_rotation(yaw: float) -> int:
    """RotationSegment.convertToSegment(yaw + 180): the text faces the player."""
    return math.floor((180.0 + yaw) * 16.0 / 360.0 + 0.5) & 15


_SEGMENT = {"south": 0, "west": 4, "north": 8, "east": 12}

# floor block -> its wall variant (vanilla StandingAndWallBlockItem)
_WALL_SUFFIXES = (("_banner", "_wall_banner"), ("_head", "_wall_head"), ("_skull", "_wall_skull"),
                  ("_coral_fan", "_coral_wall_fan"))


def wall_variant(name: str) -> str | None:
    if name in WALL_VARIANTS:
        return WALL_VARIANTS[name]
    short = name.split(":")[1]
    for suffix, wall_suffix in _WALL_SUFFIXES:
        if short.endswith(suffix) and not short.endswith(wall_suffix):
            wall = "minecraft:" + short[: -len(suffix)] + wall_suffix
            if wall in BLOCK_NAME_TO_DEFAULT_STATE:
                return wall
    return None


def block_for_item(item_id: str) -> str | None:
    name = ITEM_TO_BLOCK.get(item_id, item_id)
    return name if name in BLOCK_NAME_TO_DEFAULT_STATE else None


def with_props(state: int, **changes) -> int:
    """Same block, some properties changed (unknown values leave the state as is)."""
    name, props = STATE_ID_TO_BLOCK.get(state, (None, {}))
    if name is None:
        return state
    merged = dict(props)
    for key, value in changes.items():
        if key in merged:
            merged[key] = str(value).lower()
    return BLOCK_KEY_TO_STATE_ID.get((name, tuple(sorted(merged.items()))), state)


def _state_for(name: str) -> int | None:
    return BLOCK_NAME_TO_DEFAULT_STATE.get(name)


def placement_states(item_id: str, face: int, cursor: tuple[float, float, float],
                     yaw: float, pitch: float, place_pos: tuple[int, int, int],
                     existing_state: int, get_block,
                     sneaking: bool = False) -> list[tuple[tuple[int, int, int], int]] | None:
    """
    States to place for using ``item_id`` on ``face`` (cursor = hit position
    inside the clicked block). Returns [(pos, state), ...] (the first entry is
    the main block; doors and beds add their second half), or None when the
    block cannot be placed there.
    """
    name = block_for_item(item_id)
    if name is None:
        return None
    face_name = FACE_NAMES.get(face, "up")
    horizontal = horizontal_direction(yaw)
    looking = nearest_looking_direction(yaw, pitch)
    hit_upper = cursor[1] > 0.5

    water = _is_water_source(existing_state)

    # torches, banners, heads, coral fans on a wall (the wall variant faces away from it)
    wall = wall_variant(name)
    if wall is not None:
        if face_name == "down":
            return None
        if face_name != "up":
            return [(place_pos, with_props(_state_for(wall), facing=face_name, waterlogged=water))]

    state = _state_for(name)
    props = STATE_ID_TO_BLOCK.get(state, (name, {}))[1]
    short = name.split(":")[1]
    changes: dict = {}

    if short.endswith("_hanging_sign"):
        return _hanging_sign(name, short, face_name, yaw, pitch, place_pos, get_block, sneaking, water)
    if short in ("lantern", "soul_lantern"):
        return _lantern(state, yaw, pitch, place_pos, get_block, water)
    if short == "crafter":
        # CrafterBlock: front opposite the look direction, top up (or the horizontal look for up/down fronts)
        front = OPPOSITE[looking]
        top = {"down": OPPOSITE[horizontal], "up": horizontal}.get(front, "up")
        return [(place_pos, with_props(state, orientation=f"{front}_{top}"))]

    if "facing" in props:
        six_way = "up" in _values(name, "facing")
        if short == "observer":
            changes["facing"] = looking
        elif short in LOOK_OPPOSITE_FACING:
            changes["facing"] = OPPOSITE[looking]
        elif short == "hopper":
            target = OPPOSITE[face_name]
            changes["facing"] = "down" if target in ("up", "down") else target
        elif short in CLICKED_FACE_FACING or short.endswith("shulker_box"):
            changes["facing"] = face_name
        elif "face" in props:          # lever, buttons, grindstone
            if face_name == "up":
                changes.update(face="floor", facing=horizontal)
            elif face_name == "down":
                changes.update(face="ceiling", facing=horizontal)
            else:
                changes.update(face="wall", facing=face_name)
        elif short.endswith("_trapdoor"):
            if face_name in ("up", "down"):
                changes.update(facing=OPPOSITE[horizontal], half="top" if face_name == "down" else "bottom")
            else:
                changes.update(facing=face_name, half="top" if hit_upper else "bottom")
        elif short in ("ladder", "tripwire_hook") or short.endswith("_wall_sign") or short.endswith("wall_banner"):
            if face_name in ("up", "down"):
                return None
            changes["facing"] = face_name
        elif short == "anvil" or short.endswith("_anvil"):
            changes["facing"] = CLOCKWISE[horizontal]
        elif any(short.endswith(s) for s in SAME_AS_PLAYER):
            changes["facing"] = horizontal
        elif six_way:
            changes["facing"] = OPPOSITE[looking]
        else:
            changes["facing"] = OPPOSITE[horizontal]

    if short in ("chest", "trapped_chest") and "type" in props:
        changes.update(_chest_type(name, changes.get("facing", "north"), face_name, place_pos, get_block, sneaking))

    if "axis" in props:
        changes["axis"] = {"up": "y", "down": "y", "north": "z", "south": "z",
                           "west": "x", "east": "x"}[face_name]
    if short.endswith("_slab") and "type" in props:
        existing_name, existing_props = STATE_ID_TO_BLOCK.get(existing_state, ("", {}))
        if existing_name == name and existing_props.get("type") != "double":
            changes["type"] = "double"
        else:
            changes["type"] = "top" if face_name == "down" or (face_name != "up" and hit_upper) else "bottom"
    if short.endswith("_stairs") and "half" in props:
        changes["half"] = "top" if face_name == "down" or (face_name != "up" and hit_upper) else "bottom"
    if "rotation" in props and short.endswith("_sign"):
        if face_name in ("north", "south", "west", "east"):
            wall = _state_for(name.replace("_sign", "_wall_sign"))
            if wall is not None:
                return [(place_pos, with_props(wall, facing=face_name))]
        changes["rotation"] = sign_rotation(yaw)
    if "rotation" in props and short.endswith("_banner"):
        changes["rotation"] = sign_rotation(yaw)      # BannerBlock: same segment as standing signs
    if "waterlogged" in props:
        existing_name, existing_props = STATE_ID_TO_BLOCK.get(existing_state, ("", {}))
        changes["waterlogged"] = existing_name == "minecraft:water" and existing_props.get("level", "0") == "0"

    state = with_props(state, **changes)
    result = [(place_pos, state)]

    x, y, z = place_pos
    if short.endswith("_door") and "half" in props:
        above = get_block(x, y + 1, z)
        if above is None or not _replaceable(above):
            return None
        result = [(place_pos, with_props(state, half="lower")),
                  ((x, y + 1, z), with_props(state, half="upper"))]
    elif short.endswith("_bed") and "part" in props:
        dx, _, dz = DIR_VECTORS[horizontal]
        head_pos = (x + dx, y, z + dz)
        head_block = get_block(*head_pos)
        if head_block is None or not _replaceable(head_block):
            return None
        result = [(place_pos, with_props(state, part="foot")), (head_pos, with_props(state, part="head"))]
    elif short in TALL_PLANTS and "half" in props:
        above = get_block(x, y + 1, z)
        if above is None or not _replaceable(above):
            return None
        upper = with_props(state, half="upper", waterlogged=_is_water_source(above))
        result = [(place_pos, with_props(state, half="lower")), ((x, y + 1, z), upper)]
    if not can_survive(name, place_pos, get_block, water):
        return None
    return result


def _chest_type(name, facing, face_name, pos, get_block, sneaking) -> dict:
    """ChestBlock.getStateForPlacement: join a single chest beside it (sneaking: only the clicked one)."""
    ccw = {v: k for k, v in CLOCKWISE.items()}

    def partner_facing(direction):
        dx, dy, dz = DIR_VECTORS[direction]
        state = get_block(pos[0] + dx, pos[1] + dy, pos[2] + dz)
        other_name, other_props = STATE_ID_TO_BLOCK.get(state or 0, ("", {}))
        if other_name == name and other_props.get("type") == "single":
            return other_props.get("facing")
        return None

    kind = "single"
    horizontal_face = face_name in CLOCKWISE
    if horizontal_face and sneaking:
        candidate = partner_facing(OPPOSITE[face_name])
        if candidate is not None and _axis(candidate) != _axis(face_name):
            facing = candidate
            kind = "right" if ccw[facing] == OPPOSITE[face_name] else "left"
    if kind == "single" and not sneaking:
        if facing == partner_facing(CLOCKWISE[facing]):
            kind = "left"
        elif facing == partner_facing(ccw[facing]):
            kind = "right"
    return {"facing": facing, "type": kind}


def _axis(direction: str) -> str:
    return "x" if direction in ("east", "west") else ("z" if direction in ("north", "south") else "y")


def _values(name: str, prop: str) -> set[str]:
    out = set()
    for state, (block, props) in _states_of(name):
        if prop in props:
            out.add(props[prop])
    return out


_STATES_BY_NAME: dict[str, list] = {}


def _states_of(name: str):
    if not _STATES_BY_NAME:
        for state, (block, props) in STATE_ID_TO_BLOCK.items():
            _STATES_BY_NAME.setdefault(block, []).append((state, (block, props)))
    return _STATES_BY_NAME.get(name, [])


def _replaceable(state: int) -> bool:
    from handlers.play.blocks import _is_replaceable
    return _is_replaceable(state)


# --------------------------------------------------------------------------
# hanging signs and lanterns
# --------------------------------------------------------------------------

def _hanging_sign(name, short, face_name, yaw, pitch, place_pos, get_block, sneaking, water):
    """CeilingHangingSignBlock / WallHangingSignBlock.getStateForPlacement."""
    if face_name == "up":
        return None
    x, y, z = place_pos
    if face_name == "down":
        # under a full face it hangs on two chains, square to the player; otherwise (or sneaking) on one
        above = get_block(x, y + 1, z)
        attached = sneaking or not _full_bottom_face(above)
        rotation = sign_rotation(yaw) if attached else _SEGMENT[OPPOSITE[horizontal_direction(yaw)]]
        state = with_props(_state_for(name), rotation=rotation, attached=attached, waterlogged=water)
        return [(place_pos, state)]
    wall = _state_for(name.replace("_hanging_sign", "_wall_hanging_sign"))
    if wall is None:
        return None
    # the sign hangs from the clicked block beside it: its facing is square to the clicked face
    for direction in looking_directions(yaw, pitch):
        if direction in ("up", "down") or _axis(direction) == _axis(face_name):
            continue
        return [(place_pos, with_props(wall, facing=OPPOSITE[direction], waterlogged=water))]
    return None


def _lantern(state, yaw, pitch, place_pos, get_block, water):
    """LanternBlock: hang from above or stand on the block below, whichever the player looks at first."""
    x, y, z = place_pos
    for direction in looking_directions(yaw, pitch):
        if direction not in ("up", "down"):
            continue
        support = get_block(x, y + 1, z) if direction == "up" else get_block(x, y - 1, z)
        if support is not None and support != 0 and not _replaceable(support):
            return [(place_pos, with_props(state, hanging=direction == "up", waterlogged=water))]
    return None


_THIN_SUFFIXES = ("_fence", "_fence_gate", "_wall", "_pane")
_THIN = frozenset({"minecraft:iron_bars", "minecraft:chain", "minecraft:glass_pane"})


def _full_bottom_face(state) -> bool:
    """Block.isFaceFull(collision shape, DOWN), for the blocks a hanging sign hangs under."""
    if not state:
        return False
    from .rs.blocks import is_full_block
    name, props = STATE_ID_TO_BLOCK.get(state, ("", {}))
    if name in _THIN or name.endswith(_THIN_SUFFIXES):
        return False            # their collision box is a post, not the whole face
    if name.endswith("_slab"):
        return props.get("type") in ("bottom", "double")
    if name.endswith("_stairs"):
        return props.get("half") == "bottom"
    return is_full_block(state)


def _is_water_source(state) -> bool:
    """FluidState of the block is a water source (still water or a waterlogged block)."""
    name, props = STATE_ID_TO_BLOCK.get(state or 0, ("", {}))
    if name == "minecraft:water":
        return props.get("level", "0") == "0"
    return props.get("waterlogged") == "true"


# --------------------------------------------------------------------------
# canSurvive for plants (vanilla mayPlaceOn), checked when placing
# --------------------------------------------------------------------------

def _block_tag(tag: str) -> frozenset:
    cached = _TAG_CACHE.get(tag)
    if cached is None:
        from protocol.gamedata import tags
        from .chunk_io import _load_blocks_json
        if not _BLOCK_NAMES_BY_ID:
            _BLOCK_NAMES_BY_ID.update({b["id"]: "minecraft:" + b["name"] for b in _load_blocks_json()})
        ids = tags().get("minecraft:block", {}).get("minecraft:" + tag, [])
        cached = _TAG_CACHE[tag] = frozenset(_BLOCK_NAMES_BY_ID[i] for i in ids if i in _BLOCK_NAMES_BY_ID)
    return cached


_TAG_CACHE: dict[str, frozenset] = {}
_BLOCK_NAMES_BY_ID: dict[int, str] = {}

# BushBlock.mayPlaceOn: dirt or farmland
_BUSHES = frozenset({
    "dandelion", "poppy", "blue_orchid", "allium", "azure_bluet", "red_tulip", "orange_tulip", "white_tulip",
    "pink_tulip", "oxeye_daisy", "cornflower", "lily_of_the_valley", "torchflower",
    "oak_sapling", "spruce_sapling", "birch_sapling", "jungle_sapling", "acacia_sapling", "cherry_sapling",
    "dark_oak_sapling", "short_grass", "fern", "tall_grass", "large_fern", "sunflower", "lilac", "rose_bush",
    "peony", "pitcher_plant", "sweet_berry_bush", "pink_petals",
})
_ON_FARMLAND = frozenset({"wheat", "carrots", "potatoes", "beetroots", "melon_stem", "pumpkin_stem",
                          "torchflower_crop", "pitcher_crop"})
_NETHER_PLANTS = frozenset({"crimson_fungus", "warped_fungus", "crimson_roots", "warped_roots", "nether_sprouts"})


def can_survive(name: str, pos, get_block, water: bool = False) -> bool:
    """Block.canSurvive of plants and floating blocks at ``pos`` (other blocks: always)."""
    short = name.split(":")[1]
    x, y, z = pos
    below_state = get_block(x, y - 1, z)
    below = STATE_ID_TO_BLOCK.get(below_state or 0, ("minecraft:air", {}))[0]

    def on(*tag_names, extra=()):
        return below in extra or any(below in _block_tag(t) for t in tag_names)

    if short in _BUSHES:
        return on("dirt", extra=("minecraft:farmland",))
    if short == "wither_rose":
        return on("dirt", extra=("minecraft:farmland", "minecraft:netherrack", "minecraft:soul_sand",
                                 "minecraft:soul_soil"))
    if short in _ON_FARMLAND:
        return below == "minecraft:farmland"
    if short == "nether_wart":
        return below == "minecraft:soul_sand"
    if short == "dead_bush":
        return on("dead_bush_may_place_on")
    if short in ("azalea", "flowering_azalea", "mangrove_propagule"):
        return on("dirt", extra=("minecraft:farmland", "minecraft:clay"))
    if short in _NETHER_PLANTS:
        return on("nylium", "dirt", extra=("minecraft:farmland", "minecraft:mycelium", "minecraft:soul_soil"))
    if short in ("bamboo", "bamboo_sapling"):
        return on("bamboo_plantable_on", extra=("minecraft:bamboo", "minecraft:bamboo_sapling"))
    if short == "big_dripleaf":
        return on("big_dripleaf_placeable", extra=("minecraft:big_dripleaf", "minecraft:big_dripleaf_stem"))
    if short == "small_dripleaf":
        return on("small_dripleaf_placeable") or (water and on("dirt", extra=("minecraft:farmland",)))
    if short == "cactus":
        return on("sand", extra=("minecraft:cactus",))
    if short == "sugar_cane":
        if below == "minecraft:sugar_cane":
            return True
        if not on("dirt", "sand"):
            return False
        return any(_is_water_source(get_block(x + dx, y - 1, z + dz))
                   or STATE_ID_TO_BLOCK.get(get_block(x + dx, y - 1, z + dz) or 0, ("", {}))[0]
                   in ("minecraft:water", "minecraft:frosted_ice")
                   for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)))
    if short in ("chorus_flower", "chorus_plant"):
        return below in ("minecraft:end_stone", "minecraft:chorus_plant")
    if short in ("lily_pad", "frogspawn"):
        # WaterlilyBlock / FrogspawnBlock: on a water source (lily pads also on ice), nothing above
        if short == "lily_pad" and below in ("minecraft:ice", "minecraft:frosted_ice"):
            return not water
        return _is_water_source(below_state) and not water
    return True
