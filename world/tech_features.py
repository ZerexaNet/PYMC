"""
生电（technical Minecraft）特性开关。

每个开关默认 ``true``，即原版 1.21.1 行为；设为 ``false`` 时真正禁用对应
机制。Python 红石引擎直接读取这里的值（world/rs/piston.py、blocks.py、
core.py 中的检查点）；C++ 原生引擎保存一份副本，创建引擎时和每次修改时
通过 ``vrs_set_rule`` 同步（world/rs/native.py），所以开关在两种引擎下
行为相同，关闭开关也不需要退回 Python 引擎。

另有原版配置项 ``max-chained-neighbor-updates``（整数，连锁方块更新上限，
超过后跳过剩余更新，负数为不限）。

可在 server.properties 中配置，也可以用 ``/techrule`` 在运行中切换。

``update-suppression``（更新抑制）为 ``true`` 时连锁更新上限生效；更新链中出现
异常时整条链中断，已改的方块保留，记日志，服务器继续运行（原版在计划刻里出
异常会崩服，这里不会）。为 ``false`` 时不设上限，出错的更新只跳过它自己，其余
照常跑完。查过 1.21.1 的方块代码，没有找到能自然触发异常的办法，所以平时起
作用的只有连锁更新上限。

另有非原版功能开关（默认 ``false``，开启后才生效）：
- hopper-counter（漏斗计数器，Carpet hopperCounters）：指向羊毛的漏斗按颜色
  计数并销毁物品，/counter 查看和重置，见 world/hopper_counter.py。漏斗只在
  C++ 引擎里实现，所以只在 C++ 引擎下生效。
"""

from __future__ import annotations

import logging
import weakref

logger = logging.getLogger("PyMC.生电")

# 配置键 -> 说明（布尔开关）
FEATURES = {
    "tnt-duplication": "TNT 复制（活塞推动期间被点燃/破坏的方块仍被放到新位置）",
    "quasi-connectivity": "准连接（活塞/发射器/投掷器被其上方方块周围的信号充能）",
    "bud-switch": "BUD（活塞只在收到方块更新时才重新检查充能状态）",
    "zero-tick-piston": "0t 活塞（同刻快速收回、粘性活塞甩出方块）；关闭后等推出完成再收回",
    "rail-duplication": "铁轨复制（铁轨可被活塞推动）",
    "carpet-duping": "地毯复制（地毯可被活塞推动而非破坏）",
    "update-suppression": "更新抑制（连锁更新上限生效，链中出错则中断整条链）；关闭后不设上限，出错的更新只跳过自己",
    "gravity-block-duping": "重力方块复制（沙/砂砾/混凝土粉末/铁砧等可被活塞推动）",
}

# 配置键 -> 说明（非原版功能开关，默认 false）
EXTRAS = {
    "hopper-counter": "漏斗计数器（Carpet）：指向羊毛的漏斗按颜色计数并销毁物品，/counter 查看/重置",
}

# 配置键 -> (默认值, 说明)（整数设置）
LIMITS = {
    "max-chained-neighbor-updates": (1000000, "连锁方块更新上限（原版配置项），超过后跳过剩余更新；负数为不限"),
}

# id understood by vrs_set_rule (native/vanilla/engine.h, Level::RULE_*)
NATIVE_IDS = {
    "quasi-connectivity": 0, "zero-tick-piston": 1, "tnt-duplication": 2, "max-chained-neighbor-updates": 3,
    "bud-switch": 4, "rail-duplication": 5, "carpet-duping": 6, "gravity-block-duping": 7,
    "hopper-counter": 8, "update-suppression": 9,
}

_flags = {key: True for key in FEATURES} | {key: False for key in EXTRAS}
_limits = {key: default for key, (default, _) in LIMITS.items()}
_listeners: list = []          # weak references to callables (name, value)


def enabled(name: str) -> bool:
    return _flags.get(name, True)


def limit(name: str) -> int:
    return _limits[name]


def names() -> list[str]:
    return list(FEATURES) + list(EXTRAS) + list(LIMITS)


def default(name: str):
    if name in LIMITS:
        return LIMITS[name][0]
    return name not in EXTRAS


def description(name: str) -> str:
    if name in LIMITS:
        return LIMITS[name][1]
    return EXTRAS[name] if name in EXTRAS else FEATURES[name]


def get(name: str):
    return _limits[name] if name in LIMITS else _flags[name]


def parse(name: str, raw):
    """Convert user / config input; ValueError when invalid or unknown."""
    if name in LIMITS:
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 需要整数") from None
    if name not in FEATURES and name not in EXTRAS:
        raise ValueError(f"未知开关: {name}")
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    raise ValueError(f"{name} 需要 true/false")


def _notify(name: str, value) -> None:
    for ref in list(_listeners):
        listener = ref()
        if listener is None:
            _listeners.remove(ref)
            continue
        try:
            listener(name, value)
        except Exception:
            logger.exception(f"Applying {name} failed")


def set_value(name: str, raw):
    value = parse(name, raw)
    if name in LIMITS:
        _limits[name] = value
    else:
        _flags[name] = value
    _notify(name, value)
    return value


def set_feature(name: str, value: bool) -> None:
    if name in _flags:
        set_value(name, bool(value))


def subscribe(listener) -> None:
    """Call ``listener(name, value)`` on every change (held weakly; bound methods supported)."""
    ref = weakref.WeakMethod(listener) if hasattr(listener, "__self__") else weakref.ref(listener)
    _listeners.append(ref)


def apply_config(config: dict) -> list[str]:
    """从 server.properties 配置 dict 应用开关，返回被关闭的开关名。"""
    for key in names():
        try:
            set_value(key, config.get(key, default(key)))
        except ValueError:
            logger.warning(f"配置项 {key} 无效，使用默认值 {default(key)}")
            set_value(key, default(key))
    return disabled_features()


def disabled_features() -> list[str]:
    """Vanilla behaviours switched off (non-vanilla extras are not counted)."""
    return [key for key in FEATURES if not _flags[key]]


def reset() -> None:
    for key in names():
        set_value(key, default(key))
