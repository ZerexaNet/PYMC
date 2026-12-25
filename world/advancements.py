# ============================================================
# PyMC - advancements (进度, 1.12+)
#
# All 122 vanilla 1.21.1 advancements with a display, from world/data/advancements.json
# (tools/gen_advancement_data.py). world/advancement_triggers.py decides when a criterion is met.
#
# A player's progress lives in world/advancements/<uuid>.json in the vanilla format. The client
# gets the advancements that are visible to this player (AdvancementVisibilityEvaluator), at the
# places TreeNodePosition computes; it shows the toast itself when one is completed.
# ============================================================

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import time

from protocol.data_types import (write_boolean, write_float, write_int, write_long,
                                 write_string, write_varint)
from protocol.text import encode_component, player_name, translate

logger = logging.getLogger("PyMC.进度")

NAMESPACE = "minecraft:"
CHECK_INTERVAL = 20             # ticks between inventory and location checks
PROTOCOL_1_21_1 = 767           # the packet layout below is the 1.21.1 one
FRAMES = ("task", "challenge", "goal")
_COLORS = {"task": "green", "challenge": "dark_purple", "goal": "green"}
_DATE = "%Y-%m-%d %H:%M:%S %z"
# criteria of PyMC before the vanilla data was used -> the vanilla one
_OLD_CRITERIA = {("adventure/enchant_item", "enchanted_item"): ("story/enchant_item", "enchanted_item"),
                 ("adventure/kill_a_mob", "killed_mob"): ("adventure/kill_a_mob", "minecraft:zombie")}


@dataclass(eq=False)
class Advancement:
    key: str                                  # "story/root" (without namespace)
    parent: str | None
    title: dict                               # text components
    description: dict
    icon: dict                                # {"id": ..., "count": ..., "components": ...}
    criteria: dict                            # criterion name -> (trigger, conditions)
    requirements: tuple                       # AND of OR-groups of criterion names
    frame: str = "task"
    background: str | None = None
    toast: bool = True
    announce: bool = True
    hidden: bool = False
    telemetry: bool = False
    experience: int = 0
    x: float = 0.0
    y: float = 0.0
    children: list = field(default_factory=list, repr=False)

    @property
    def id(self) -> str:
        return NAMESPACE + self.key


def _load_all() -> tuple[Advancement, ...]:
    raw = json.loads((Path(__file__).resolve().parent / "data" / "advancements.json").read_text(encoding="utf-8"))
    out = []
    for key, entry in raw.items():
        display = entry["display"]
        out.append(Advancement(
            key, entry.get("parent"), display["title"], display["description"], display["icon"],
            {name: (c["trigger"], c["conditions"]) for name, c in entry["criteria"].items()},
            tuple(tuple(group) for group in entry["requirements"]), display.get("frame", "task"),
            display.get("background"), display.get("show_toast", True), display.get("announce_to_chat", True),
            display.get("hidden", False), entry.get("sends_telemetry_event", False),
            entry.get("rewards", {}).get("experience", 0)))
    return tuple(out)


class _Position:
    """TreeNodePosition: the places in the advancement screen."""

    def __init__(self, adv: Advancement, parent, previous, index: int, depth: int):
        self.adv, self.parent, self.previous, self.index, self.x = adv, parent, previous, index, depth
        self.ancestor, self.thread, self.children = self, None, []
        self.y, self.mod, self.change, self.shift = -1.0, 0.0, 0.0, 0.0
        for child in adv.children:
            self.children.append(_Position(child, self, self.children[-1] if self.children else None,
                                           len(self.children) + 1, depth + 1))

    def first_walk(self) -> None:
        if not self.children:
            self.y = self.previous.y + 1.0 if self.previous is not None else 0.0
            return
        default = self.children[0]
        for child in self.children:
            child.first_walk()
            default = child.apportion(default)
        self.execute_shifts()
        middle = (self.children[0].y + self.children[-1].y) / 2.0
        if self.previous is not None:
            self.y = self.previous.y + 1.0
            self.mod = self.y - middle
        else:
            self.y = middle

    def second_walk(self, shift: float, lowest: float) -> float:
        self.y += shift
        lowest = min(lowest, self.y)
        for child in self.children:
            lowest = child.second_walk(shift + self.mod, lowest)
        return lowest

    def third_walk(self, shift: float) -> None:
        self.y += shift
        for child in self.children:
            child.third_walk(shift)

    def execute_shifts(self) -> None:
        shift = change = 0.0
        for child in reversed(self.children):
            child.y += shift
            child.mod += shift
            change += child.change
            shift += child.shift + change

    def first(self):
        return self.thread or (self.children[0] if self.children else None)

    def last(self):
        return self.thread or (self.children[-1] if self.children else None)

    def apportion(self, default):
        if self.previous is None:
            return default
        inner = outer = self
        other, first = self.previous, self.parent.children[0]
        shift_inner = shift_outer = self.mod
        shift_other, shift_first = other.mod, first.mod
        while other.last() is not None and inner.first() is not None:
            other, inner, first, outer = other.last(), inner.first(), first.first(), outer.last()
            outer.ancestor = self
            move = other.y + shift_other - (inner.y + shift_inner) + 1.0
            if move > 0.0:
                source = other.ancestor if other.ancestor in self.parent.children else default
                source.move_subtree(self, move)
                shift_inner += move
                shift_outer += move
            shift_other += other.mod
            shift_inner += inner.mod
            shift_first += first.mod
            shift_outer += outer.mod
        if other.last() is not None and outer.last() is None:
            outer.thread = other.last()
            outer.mod += shift_other - shift_outer
        else:
            if inner.first() is not None and first.first() is None:
                first.thread = inner.first()
                first.mod += shift_inner - shift_first
            default = self
        return default

    def move_subtree(self, node, move: float) -> None:
        between = node.index - self.index
        if between:
            node.change -= move / between
            self.change += move / between
        node.shift += move
        node.y += move
        node.mod += move

    def finish(self) -> None:
        self.adv.x, self.adv.y = float(self.x), self.y
        for child in self.children:
            child.finish()


ADVANCEMENTS: tuple[Advancement, ...] = _load_all()
BY_KEY: dict[str, Advancement] = {a.key: a for a in ADVANCEMENTS}
for _a in ADVANCEMENTS:
    if _a.parent is not None:
        BY_KEY[_a.parent].children.append(_a)
ROOTS = tuple(a for a in ADVANCEMENTS if a.parent is None)
for _a in ROOTS:
    _tree = _Position(_a, None, None, 1, 0)
    _tree.first_walk()
    _lowest = _tree.second_walk(0.0, _tree.y)
    if _lowest < 0.0:
        _tree.third_walk(-_lowest)
    _tree.finish()


def descendants(key: str) -> list[Advancement]:
    out, stack = [], list(BY_KEY[key].children)
    while stack:
        node = stack.pop()
        out.append(node)
        stack.extend(node.children)
    return out


def ancestors(key: str) -> list[Advancement]:
    out, parent = [], BY_KEY[key].parent
    while parent is not None:
        out.append(BY_KEY[parent])
        parent = BY_KEY[parent].parent
    return out


# ------------------------------------------------------------ progress state

def _time(value) -> int | None:
    """Milliseconds of a saved time: the vanilla text, or the number older PyMC versions wrote."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    try:
        return int(datetime.strptime(value, _DATE).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _clean(raw) -> dict:
    """Keep only known advancements and criteria from a saved file."""
    progress: dict[str, dict[str, int]] = {}
    if not isinstance(raw, dict):
        return progress
    for name, entry in raw.items():
        criteria = entry.get("criteria", {}) if isinstance(entry, dict) else None
        if not isinstance(criteria, dict):
            continue
        for criterion, when in criteria.items():
            key = name.removeprefix(NAMESPACE)
            key, criterion = _OLD_CRITERIA.get((key, criterion), (key, criterion))
            when = _time(when)
            if key in BY_KEY and criterion in BY_KEY[key].criteria and when is not None:
                progress.setdefault(key, {})[criterion] = when
    return progress


def _path(server, player_uuid) -> Path:
    return Path(server.world_storage.world_dir) / "advancements" / f"{player_uuid}.json"


def load(server, conn) -> None:
    """Read the player's progress into conn.advancement_progress (empty when there is none)."""
    progress: dict = {}
    try:
        path = _path(server, conn.uuid)
        if path.exists():
            progress = _clean(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        logger.warning(f"无法读取 {conn.username} 的进度: {e}")
    conn.advancement_progress = progress


def save(server, conn) -> None:
    progress = getattr(conn, "advancement_progress", None)
    if progress is None or getattr(conn, "uuid", None) is None:
        return
    data: dict = {NAMESPACE + key: {
        "criteria": {name: datetime.fromtimestamp(when / 1000).astimezone().strftime(_DATE)
                     for name, when in criteria.items()},
        "done": is_done(BY_KEY[key], criteria)} for key, criteria in progress.items() if criteria}
    path = _path(server, conn.uuid)
    try:
        # what PyMC does not know (recipes of an imported world) stays in the file
        if path.exists():
            old = json.loads(path.read_text(encoding="utf-8"))
            data = {k: v for k, v in old.items() if k.startswith("minecraft:recipes/")} | data
    except (OSError, ValueError, AttributeError):
        pass
    data["DataVersion"] = 3955
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        logger.warning(f"无法保存 {conn.username} 的进度: {e}")


def is_done(adv: Advancement, criteria: dict) -> bool:
    return all(any(name in criteria for name in group) for group in adv.requirements)


def is_complete(conn, key: str) -> bool:
    return is_done(BY_KEY[key], conn.advancement_progress.get(key, {}))


def visible(conn) -> set[str]:
    """AdvancementVisibilityEvaluator: completed ones, the way to them, and up to 2 steps after them."""
    out: set[str] = set()

    def visit(adv: Advancement, rules: tuple) -> bool:
        done = is_complete(conn, adv.key)
        rules = (("show" if done else "hide" if adv.hidden else None), *rules[:2])
        any_done = done
        for child in adv.children:
            any_done |= visit(child, rules)
        if any_done or next((rule for rule in rules if rule is not None), None) == "show":
            out.add(adv.key)
        return any_done
    for root in ROOTS:
        visit(root, ())
    return out


# ------------------------------------------------------------ packets

def _icon(adv: Advancement):
    from world.inventory import ItemStack
    # the components the item encoder of PyMC knows; only two hidden and one unreachable icon have any
    components = {k.removeprefix("minecraft:"): v for k, v in adv.icon.get("components", {}).items()}
    return ItemStack(adv.icon["id"], adv.icon.get("count", 1), 0,
                     {k: v for k, v in components.items() if k == "banner_patterns"})


def _encode(conn, reset: bool, added, removed, changed) -> bytes:
    """Update Advancements. added: advancements, removed: keys, changed: advancements whose progress to send."""
    from world.inventory import encode_slot_entry
    pv = conn.protocol_version
    out = bytearray(write_boolean(reset))
    out += write_varint(len(added))
    for adv in added:
        out += write_string(adv.id)
        if adv.parent is None:
            out += write_boolean(False)
        else:
            out += write_boolean(True) + write_string(NAMESPACE + adv.parent)
        out += write_boolean(True)                                   # display info
        out += encode_component(adv.title, pv)
        out += encode_component(adv.description, pv)
        out += encode_slot_entry(_icon(adv))
        out += write_varint(FRAMES.index(adv.frame))
        flags = (1 if adv.background else 0) | (2 if adv.toast else 0) | (4 if adv.hidden else 0)
        out += write_int(flags)
        if adv.background:
            out += write_string(adv.background)
        out += write_float(adv.x) + write_float(adv.y)
        out += write_varint(len(adv.requirements))                   # requirements
        for group in adv.requirements:
            out += write_varint(len(group))
            for name in group:
                out += write_string(name)
        out += write_boolean(adv.telemetry)
    out += write_varint(len(removed))
    for key in removed:
        out += write_string(NAMESPACE + key)
    out += write_varint(len(changed))
    for adv in changed:
        criteria = conn.advancement_progress.get(adv.key, {})
        out += write_string(adv.id)
        out += write_varint(len(adv.criteria))
        for name in adv.criteria:
            out += write_string(name)
            when = criteria.get(name)
            if when is None:
                out += write_boolean(False)
            else:
                out += write_boolean(True) + write_long(when)
    return bytes(out)


async def _send(conn, payload: bytes) -> None:
    from protocol.packet_map import get_clientbound_packet
    pid = get_clientbound_packet(conn.protocol_version, "advancements")
    if pid is None or conn.protocol_version != PROTOCOL_1_21_1:
        return     # other protocol versions are not implemented yet
    await conn.send_packet(pid, payload)


async def send_full(conn) -> None:
    """Everything this player can see (sent on join)."""
    conn.advancements_shown = visible(conn)
    shown = [a for a in ADVANCEMENTS if a.key in conn.advancements_shown]
    await _send(conn, _encode(conn, True, shown, (), shown))


async def send_update(conn, advs) -> None:
    """PlayerAdvancements.flushDirty: new and no longer visible ones, and the progress that changed.
    An advancement the client has is not sent again: it would lose its place in the tree."""
    if not advs:
        return
    before = getattr(conn, "advancements_shown", None) or set()
    now = conn.advancements_shown = visible(conn)
    added = [a for a in ADVANCEMENTS if a.key in now - before]
    changed = [a for a in ADVANCEMENTS if a.key in now and (a in advs or a in added)]
    if added or changed or before - now:
        await _send(conn, _encode(conn, False, added, sorted(before - now), changed))


async def on_join(server, conn) -> None:
    load(server, conn)
    await send_full(conn)


def _announce(server, conn, adv: Advancement) -> None:
    """AdvancementType.createAnnouncement with Advancement.name: [title], hover shows the description."""
    if not adv.announce or not getattr(server, "gamerules", {}).get("announceAdvancements", True):
        return
    color = _COLORS[adv.frame]
    hover = {**adv.title, "color": color, "extra": [{"text": "\n"}, adv.description]}
    title = {"text": "[", "color": color, "hoverEvent": {"action": "show_text", "contents": hover},
             "extra": [adv.title, {"text": "]"}]}
    server.broadcast_system_message(translate(f"chat.type.advancement.{adv.frame}", player_name(conn), title))


async def _completed(server, conn, adv: Advancement) -> None:
    _announce(server, conn, adv)
    if adv.experience:
        from handlers.play.join import _add_player_experience
        await _add_player_experience(conn, adv.experience)


async def tick(server, tick_count: int) -> None:
    """Every tick: send what was awarded since the last tick.
    Every CHECK_INTERVAL ticks: look at each player's inventory and where they are."""
    for conn in server.get_online_players():
        if (tick_count + (getattr(conn, "entity_id", 0) or 0)) % CHECK_INTERVAL == 0:      # not all in one tick
            check_player(server, conn)
    await flush(server)


def check_player(server, conn) -> None:
    from .advancement_triggers import fire
    inventory = getattr(conn, "inventory_obj", None)
    if getattr(conn, "advancement_progress", None) is None:
        return
    if inventory is not None:
        fire(conn, "inventory_changed", server, stacks=[s for s in inventory.slots if s is not None])
    fire(conn, "location", server)


_pending: list[tuple[object, str, bool]] = []   # (conn, advancement key, done before the award)


def award(conn, key: str, criterion: str) -> None:
    """PlayerAdvancements.award. Safe to call from synchronous game code:
    the progress changes now, the client is told by flush() on the next tick."""
    adv = BY_KEY.get(key)
    progress = getattr(conn, "advancement_progress", None)
    if adv is None or progress is None or criterion not in adv.criteria:
        return
    criteria = progress.setdefault(key, {})
    if criterion in criteria:
        return
    before = is_done(adv, criteria)
    criteria[criterion] = int(time() * 1000)
    _pending.append((conn, key, before))


async def flush(server) -> None:
    """Send the progress changed by award() since the last flush, and announce completions."""
    if not _pending:
        return
    batch = _pending[:]
    _pending.clear()
    per_conn: dict[int, tuple[object, list[Advancement]]] = {}
    completed: list[tuple[object, Advancement]] = []
    for conn, key, before in batch:
        if not getattr(conn, "alive", True):
            continue
        adv = BY_KEY[key]
        entry = per_conn.setdefault(id(conn), (conn, []))
        if adv not in entry[1]:
            entry[1].append(adv)
        if not before and is_done(adv, conn.advancement_progress.get(key, {})) and (conn, adv) not in completed:
            completed.append((conn, adv))
    for conn, advs in per_conn.values():
        await send_update(conn, advs)
        save(server, conn)
    for conn, adv in completed:
        await _completed(server, conn, adv)


# ------------------------------------------------------------ commands

def _set(conn, key: str, criteria: list[str] | None, grant: bool) -> None:
    """Grant or revoke the criteria (all of the advancement when criteria is None)."""
    adv = BY_KEY[key]
    progress = conn.advancement_progress
    names = list(adv.criteria) if criteria is None else criteria
    now = int(time() * 1000)
    current = progress.setdefault(key, {})
    for name in names:
        if name not in adv.criteria:
            continue
        if grant:
            current.setdefault(name, now)
        else:
            current.pop(name, None)
    if not current:
        progress.pop(key, None)


async def apply(server, conn, action: str, mode: str, target: str | None = None,
                criterion: str | None = None) -> int:
    """
    Run one /advancement grant|revoke for one player. Returns how many advancements
    changed. Modes: everything, only <adv> [criterion], from <adv>, until <adv>,
    through <adv>.
    """
    grant = action == "grant"
    if getattr(conn, "advancement_progress", None) is None:
        load(server, conn)
    if mode == "everything":
        keys = [a.key for a in ADVANCEMENTS]
    else:
        if target is None or target.removeprefix(NAMESPACE) not in BY_KEY:
            raise ValueError(f"未知进度: {target}")
        key = target.removeprefix(NAMESPACE)
        if mode == "only":
            keys = [key]
        elif mode == "from":
            keys = [key] + [a.key for a in descendants(key)]
        elif mode == "until":
            keys = [a.key for a in ancestors(key)]
        elif mode == "through":
            keys = [a.key for a in ancestors(key)] + [key]
        else:
            raise ValueError(f"未知模式: {mode}")
    criteria = [criterion] if criterion and mode == "only" else None
    changed, completed = [], []
    for key in keys:
        done = is_complete(conn, key)
        before = dict(conn.advancement_progress.get(key, {}))
        _set(conn, key, criteria if mode == "only" else None, grant)
        if conn.advancement_progress.get(key, {}) != before:
            changed.append(BY_KEY[key])
            if not done and is_complete(conn, key):
                completed.append(BY_KEY[key])
    save(server, conn)
    await send_update(conn, changed)
    for adv in completed:
        await _completed(server, conn, adv)
    return len(changed)
