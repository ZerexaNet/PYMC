"""NBT as text: SNBT parsing (vanilla TagParser), printing (StringTagVisitor, TextComponentTagVisitor)
and paths (NbtPathArgument).

The values are the ones of protocol/nbt.py: NbtByte ... NbtDouble, int, str, list, dict and the array types.
"""

from __future__ import annotations

import math
import re
import struct

from protocol.nbt import (NbtByte, NbtDouble, NbtFloat, NbtIntArray, NbtLong, NbtLongArray, NbtShort)

MAX_DEPTH = 512
_UNQUOTED = re.compile(r"[0-9A-Za-z_\-.+]*")
_NUMBERS = (
    (re.compile(r"[-+]?(?:[0-9]+[.]?|[0-9]*[.][0-9]+)(?:e[-+]?[0-9]+)?f", re.I), NbtFloat, float),
    (re.compile(r"[-+]?(?:0|[1-9][0-9]*)b", re.I), NbtByte, int),
    (re.compile(r"[-+]?(?:0|[1-9][0-9]*)l", re.I), NbtLong, int),
    (re.compile(r"[-+]?(?:0|[1-9][0-9]*)s", re.I), NbtShort, int),
    (re.compile(r"[-+]?(?:[0-9]+[.]?|[0-9]*[.][0-9]+)(?:e[-+]?[0-9]+)?d", re.I), NbtDouble, float),
)
_INT = re.compile(r"[-+]?(?:0|[1-9][0-9]*)")
_DOUBLE = re.compile(r"[-+]?(?:[0-9]+[.]|[0-9]*[.][0-9]+)(?:e[-+]?[0-9]+)?", re.I)
_LIMITS = {NbtByte: 1 << 7, NbtShort: 1 << 15, NbtLong: 1 << 63}
_NAMES = {NbtByte: "TAG_Byte", NbtShort: "TAG_Short", int: "TAG_Int", NbtLong: "TAG_Long", NbtFloat: "TAG_Float",
          NbtDouble: "TAG_Double", str: "TAG_String", list: "TAG_List", dict: "TAG_Compound",
          bytes: "TAG_Byte_Array", NbtIntArray: "TAG_Int_Array", NbtLongArray: "TAG_Long_Array"}


class SnbtError(ValueError):
    """``component`` is the message of the vanilla parser."""

    def __init__(self, key: str, *args):
        super().__init__(key)
        self.component = {"translate": key}
        if args:
            self.component["with"] = [str(a) for a in args]


class _Reader:
    def __init__(self, text: str, at: int = 0):
        self.text, self.at = text, at

    def peek(self, offset: int = 0) -> str:
        i = self.at + offset
        return self.text[i] if i < len(self.text) else ""

    def skip_spaces(self) -> None:
        while self.peek().isspace():
            self.at += 1

    def expect(self, char: str) -> None:
        self.skip_spaces()
        if self.peek() != char:
            raise SnbtError("parsing.expected", char)
        self.at += 1

    def unquoted(self) -> str:
        found = _UNQUOTED.match(self.text, self.at)
        self.at = found.end()
        return found.group()

    def quoted(self) -> str:
        quote, out = self.peek(), []
        self.at += 1
        while True:
            char = self.peek()
            if not char:
                raise SnbtError("parsing.quote.expected.end")
            self.at += 1
            if char == quote:
                return "".join(out)
            if char == "\\":
                char = self.peek()
                if char not in (quote, "\\") or not char:
                    raise SnbtError("parsing.quote.escape", char)
                self.at += 1
            out.append(char)

    def value(self, depth: int = 0):
        self.skip_spaces()
        char = self.peek()
        if not char:
            raise SnbtError("argument.nbt.expected.value")
        if depth > MAX_DEPTH:
            raise SnbtError("arguments.nbtpath.too_deep")
        if char == "{":
            return self.compound(depth)
        if char == "[":
            if self.peek(1) not in ("", '"', "'") and self.peek(2) == ";":
                return self.array()
            return self.list(depth)
        if char in "\"'":
            return self.quoted()
        word = self.unquoted()
        if not word:
            raise SnbtError("argument.nbt.expected.value")
        return _typed(word)

    def compound(self, depth: int = 0) -> dict:
        self.expect("{")
        out: dict = {}
        self.skip_spaces()
        while self.peek() != "}":
            key = self.quoted() if self.peek() and self.peek() in "\"'" else self.unquoted()
            if not key:
                raise SnbtError("argument.nbt.expected.key")
            self.expect(":")
            out[key] = self.value(depth + 1)
            if not self.comma():
                break
        self.expect("}")
        return out

    def list(self, depth: int = 0) -> list:
        self.expect("[")
        out: list = []
        self.skip_spaces()
        while self.peek() != "]":
            item = self.value(depth + 1)
            if out and type(item) is not type(out[0]):
                raise SnbtError("argument.nbt.list.mixed", _NAMES[type(item)], _NAMES[type(out[0])])
            out.append(item)
            if not self.comma():
                break
        self.expect("]")
        return out

    def array(self):
        kind = self.peek(1)
        self.at += 3
        if kind not in "BIL":
            raise SnbtError("argument.nbt.array.invalid", kind)
        element, make = {"B": (NbtByte, lambda v: bytes(i & 255 for i in v)), "I": (int, NbtIntArray),
                         "L": (NbtLong, NbtLongArray)}[kind]
        values = []
        self.skip_spaces()
        while self.peek() != "]":
            item = self.value(1)
            if type(item) is not element:
                raise SnbtError("argument.nbt.array.mixed", _NAMES[type(item)], _NAMES[type(make([]))])
            values.append(item if element is int else item.value)
            if not self.comma():
                break
        self.expect("]")
        return make(values)

    def comma(self) -> bool:
        self.skip_spaces()
        if self.peek() != ",":
            return False
        self.at += 1
        self.skip_spaces()
        return True


def _typed(word: str):
    for pattern, make, number in _NUMBERS:
        if pattern.fullmatch(word):
            value = number(word[:-1])
            limit = _LIMITS.get(make)
            return word if limit is not None and not -limit <= value < limit else make(value)
    if _INT.fullmatch(word):
        value = int(word)
        return value if -(1 << 31) <= value < 1 << 31 else word
    if _DOUBLE.fullmatch(word):
        return NbtDouble(float(word))
    return NbtByte(int(word.lower() == "true")) if word.lower() in ("true", "false") else word


def parse_prefix(text: str):
    """The value at the start of the text, and the text after it."""
    reader = _Reader(text)
    value = reader.value()
    return value, reader.text[reader.at:]


def parse(text: str):
    value, rest = parse_prefix(text)
    if rest.strip():
        raise SnbtError("argument.nbt.trailing")
    return value


def parse_compound(text: str) -> dict:
    if not text.lstrip().startswith("{"):
        raise SnbtError("parsing.expected", "{")
    return parse(text)


# ------------------------------------------------------------------ numbers

def number(value, default=0):
    """NumericTag.getAsDouble / getAsInt: the plain number of a numeric tag, otherwise ``default``."""
    if isinstance(value, (NbtByte, NbtShort, NbtLong, NbtFloat, NbtDouble)):
        value = value.value
    return value if isinstance(value, (int, float)) else default


def is_number(value) -> bool:
    return isinstance(value, (int, NbtByte, NbtShort, NbtLong, NbtFloat, NbtDouble))


def _java(value: float, digits: str) -> str:
    """Double.toString of a number whose shortest digits are ``digits``."""
    if math.isnan(value) or math.isinf(value):
        return "NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "-0.0" if math.copysign(1, value) < 0 else "0.0"
    mantissa, _, exponent = f"{float(digits):.{max(0, len(_digits(digits)) - 1)}e}".partition("e")
    if 1e-3 <= abs(value) < 1e7:
        text = f"{float(digits):.17f}" if "e" in digits else digits
        text = text.rstrip("0") if "." in text else text + "."
        return text + "0" if text.endswith(".") else text
    return f"{mantissa if '.' in mantissa else mantissa + '.0'}E{int(exponent)}"


def _digits(text: str) -> str:
    return text.lower().partition("e")[0].lstrip("-").replace(".", "").strip("0") or "0"


def float_text(value: float) -> str:
    """Float.toString"""
    try:
        single = struct.pack(">f", value)
    except OverflowError:
        single = struct.pack(">f", math.copysign(math.inf, value))
    exact = struct.unpack(">f", single)[0]
    if not math.isfinite(exact):
        return _java(exact, "0")
    for precision in range(1, 10):
        text = f"{exact:.{precision}g}"
        if struct.pack(">f", float(text)) == single:
            return _java(exact, repr(float(text)))
    return _java(exact, repr(exact))


def double_text(value: float) -> str:
    return _java(float(value), repr(float(value)))


# ------------------------------------------------------------------ printing

_SIMPLE = re.compile(r"[A-Za-z0-9._+-]+")


def quote(text: str) -> str:
    """StringTag.quoteAndEscape"""
    mark = "'" if '"' in text and text.find('"') < (text + "'").find("'") else '"'
    return mark + text.replace("\\", "\\\\").replace(mark, "\\" + mark) + mark


def _number_text(value) -> tuple[str, str]:
    """(digits, suffix)"""
    if isinstance(value, bool):
        return str(int(value)), "b"
    if isinstance(value, int):
        return str(value), ""
    if isinstance(value, NbtByte):
        return str((value.value + 128) % 256 - 128), "b"
    if isinstance(value, NbtShort):
        return str(value.value), "s"
    if isinstance(value, NbtLong):
        return str(value.value), "L"
    if isinstance(value, NbtDouble):
        return double_text(value.value), "d"
    return float_text(value.value if isinstance(value, NbtFloat) else value), "f"


def _array(value) -> tuple[str, list[str], str] | None:
    if isinstance(value, bytes):
        return "B", [str((b + 128) % 256 - 128) for b in value], "B"
    if isinstance(value, NbtIntArray):
        return "I", [str(v) for v in value.values], ""
    if isinstance(value, NbtLongArray):
        return "L", [str(v) for v in value.values], "L"
    return None


def to_snbt(value) -> str:
    """Tag.toString"""
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, dict):
        return "{" + ",".join(f"{_key(k)}:{to_snbt(value[k])}" for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(to_snbt, value)) + "]"
    array = _array(value)
    if array is not None:
        return f"[{array[0]};" + ",".join(v + array[2] for v in array[1]) + "]"
    return "".join(_number_text(value))


def _key(name: str) -> str:
    return name if _SIMPLE.fullmatch(name) else quote(name)


def to_component(value) -> dict:
    """NbtUtils.toPrettyComponent: what /data get shows."""
    parts: list = []
    _show(value, parts, 0)
    return {"text": "", "extra": parts}


def _show(value, out: list, depth: int) -> None:
    def gold(text):
        out.append({"text": text, "color": "gold"})

    def red(text):
        if text:
            out.append({"text": text, "color": "red"})

    def plain(text):
        if out and set(out[-1]) == {"text"}:
            out[-1]["text"] += text
        else:
            out.append({"text": text})
    if isinstance(value, str):
        quoted = quote(value)
        plain(quoted[0])
        out.append({"text": quoted[1:-1], "color": "green"})
        plain(quoted[-1])
    elif isinstance(value, dict):
        if not value:
            plain("{}")
        elif depth >= 64:
            plain("{")
            out.append({"text": "<...>", "color": "gray"})
            plain("}")
        else:
            plain("{")
            for i, (key, item) in enumerate(value.items()):
                plain(", " if i else "")
                if _SIMPLE.fullmatch(key):
                    out.append({"text": key, "color": "aqua"})
                else:
                    quoted = quote(key)
                    plain(quoted[0])
                    out.append({"text": quoted[1:-1], "color": "aqua"})
                    plain(quoted[-1])
                plain(": ")
                _show(item, out, depth + 1)
            plain("}")
    elif isinstance(value, list):
        plain("[")
        for i, item in enumerate(value):
            plain(", " if i else "")
            _show(item, out, depth + 1)
        plain("]")
    else:
        array = _array(value)
        if array is None:
            digits, suffix = _number_text(value)
            gold(digits)
            red(suffix)
            return
        plain("[")
        red(array[0])
        plain(";")
        for i, digits in enumerate(array[1][:128]):
            plain("," if i else "")
            plain(" ")
            gold(digits)
            red(array[2])
        plain("]")


# ------------------------------------------------------------------ paths

class NbtPath:
    """NbtPathArgument.NbtPath: ``a.b[0]."c d"[{id:"x"}]``, ``{...}`` and ``[]``."""

    def __init__(self, text: str):
        """The path at the start of the text; ``rest`` is what follows it."""
        reader = _Reader(text)
        self.nodes: list = []              # ("key", name, filter or None) ("index", i) ("all",) ("match", filter)
        if reader.peek() == "{":
            self.nodes.append(("root", reader.compound()))
        while reader.peek() not in ("", " "):
            char = reader.peek()
            if char == "[":
                reader.at += 1
                if reader.peek() == "{":
                    self.nodes.append(("match", reader.compound()))
                elif reader.peek() == "]":
                    self.nodes.append(("all",))
                else:
                    index = reader.unquoted()
                    if not _INT.fullmatch(index):
                        raise SnbtError("arguments.nbtpath.node.invalid")
                    self.nodes.append(("index", int(index)))
                reader.expect("]")
            else:
                if self.nodes:
                    reader.expect(".")
                if reader.peek() and reader.peek() in "\"'":
                    name = reader.quoted()
                else:
                    start = reader.at
                    while reader.peek() not in ("", " ", '"', "'", "[", "]", ".", "{", "}"):
                        reader.at += 1
                    name = text[start:reader.at]
                if not name:
                    raise SnbtError("arguments.nbtpath.node.invalid")
                self.nodes.append(("key", name, reader.compound() if reader.peek() == "{" else None))
        if not self.nodes:
            raise SnbtError("arguments.nbtpath.node.invalid")
        self.text = text[:reader.at]
        self.rest = text[reader.at:].strip()

    def _step(self, node, holders: list, create=None) -> list:
        """The (container, key) slots of the node in every value; ``create`` makes missing keys."""
        slots = []
        for value in holders:
            if node[0] == "root":
                if matches(node[1], value):
                    slots.append((None, value))
            elif node[0] == "key":
                if isinstance(value, dict):
                    if node[1] not in value and create is not None:
                        value[node[1]] = create()
                    if node[1] in value and (node[2] is None or matches(node[2], value[node[1]])):
                        slots.append((value, node[1]))
            elif isinstance(value, list):
                if node[0] == "index":
                    if -len(value) <= node[1] < len(value):
                        slots.append((value, node[1] % len(value)))
                else:
                    slots += [(value, i) for i, item in enumerate(value)
                              if node[0] == "all" or matches(node[1], item)]
            elif node[0] == "index" and isinstance(value, (NbtIntArray, NbtLongArray)):
                if -len(value.values) <= node[1] < len(value.values):
                    slots.append((value.values, node[1] % len(value.values)))
        return slots

    @staticmethod
    def _read(slot):
        return slot[1] if slot[0] is None else slot[0][slot[1]]

    def _slots(self, root: dict, create: bool = False) -> list:
        values, slots = [root], []
        for i, node in enumerate(self.nodes):
            following = self.nodes[i + 1][0] if i + 1 < len(self.nodes) else None
            make = (dict if following in ("key", "root") else list) if create and following else None
            slots = self._step(node, values, make)
            values = [self._read(s) for s in slots]
        return slots

    def get(self, root: dict) -> list:
        found = [self._read(s) for s in self._slots(root)]
        if not found:
            raise SnbtError("arguments.nbtpath.nothing_found", self.text)
        return found

    def set(self, root: dict, value) -> int:
        """How many places changed."""
        last = self.nodes[-1]
        if last[0] == "key":
            parents = NbtPath.__new__(NbtPath)
            parents.nodes, parents.text = self.nodes[:-1], self.text
            holders = [root]
            if parents.nodes:
                holders = [self._read(s) for s in self._step_all(root)]
            slots = [(h, last[1]) for h in holders if isinstance(h, dict)]
        else:
            slots = self._slots(root)
        changed = 0
        for holder, key in slots:
            if holder is None:
                continue
            old = holder.get(key) if isinstance(holder, dict) else holder[key]
            if old is None or not same(old, value):
                holder[key] = copy(value)
                changed += 1
        return changed

    def _step_all(self, root: dict) -> list:
        values, slots = [root], []
        for i, node in enumerate(self.nodes[:-1]):
            make = dict if self.nodes[i + 1][0] in ("key", "root") else list
            slots = self._step(node, values, make)
            values = [self._read(s) for s in slots]
        return slots

    def remove(self, root: dict) -> int:
        slots = [s for s in self._slots(root) if s[0] is not None]
        for holder, key in reversed(slots):
            del holder[key]
        return len(slots)


def matches(wanted, value) -> bool:
    """NbtUtils.compareNbt with partial lists: every entry of ``wanted`` is in ``value``."""
    if isinstance(wanted, dict):
        return isinstance(value, dict) and all(k in value and matches(v, value[k]) for k, v in wanted.items())
    if isinstance(wanted, list) and isinstance(value, list):
        if not wanted:
            return not value
        return all(any(matches(w, v) for v in value) for w in wanted)
    return same(wanted, value)


def same(a, b) -> bool:
    return type(a) is type(b) and to_snbt(a) == to_snbt(b)


def copy(value):
    if isinstance(value, dict):
        return {k: copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [copy(v) for v in value]
    if isinstance(value, (NbtIntArray, NbtLongArray)):
        return type(value)(list(value.values))
    return value


def merge(into: dict, other: dict) -> dict:
    """CompoundTag.merge"""
    for key, value in other.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            merge(into[key], value)
        else:
            into[key] = copy(value)
    return into


def split_arguments(text: str, count: int) -> tuple[list[str], str]:
    """The first ``count`` arguments of a command as they were typed, and the rest."""
    out, at = [], 0
    while len(out) < count:
        while at < len(text) and text[at] == " ":
            at += 1
        if at >= len(text):
            break
        start, depth, mark = at, 0, ""
        while at < len(text) and (text[at] != " " or depth or mark):
            char = text[at]
            if mark:
                if char == "\\":
                    at += 1
                elif char == mark:
                    mark = ""
            elif char in "\"'" and depth:
                mark = char
            elif char in "[{":
                depth += 1
            elif char in "]}":
                depth -= 1
            at += 1
        out.append(text[start:at])
    return out, text[at:].strip()
