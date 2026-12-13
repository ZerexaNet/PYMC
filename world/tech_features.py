"""
生电（technical Minecraft）特性开关。

每个开关默认 ``true``，即原版 1.21.1 行为；设为 ``false`` 时在 Python
红石引擎中真正禁用对应机制（见 world/rs/piston.py、world/rs/blocks.py、
world/rs/core.py 中的检查点）。

C++ 原生引擎没有这些开关：任一开关关闭时 create_engine 自动回退到
Python 引擎并打日志，保证开关一定生效；全部开启（默认）时仍走原生引擎。

未提供开关的机制：
- update-suppression（更新抑制）：本引擎没有可独立开关的更新抑制路径
  （更新链过深时只是截断并打日志），不做假开关。
- hopper-counter（漏斗计数器）：Python 引擎不搬运漏斗物品、也没有计数
  模式，不做假开关。
"""

from __future__ import annotations

# 配置键 -> 说明
FEATURES = {
    "tnt-duplication": "TNT 复制（活塞推动期间被点燃的 TNT 仍被放到新位置）",
    "quasi-connectivity": "准连接（活塞/发射器/投掷器被其上方方块周围的信号充能）",
    "bud-switch": "BUD（活塞只在收到方块更新时才重新检查充能状态）",
    "zero-tick-piston": "0t 活塞（同刻快速收回、粘性活塞甩出方块）",
    "rail-duplication": "铁轨复制（铁轨可被活塞推动）",
    "carpet-duping": "地毯复制（地毯可被活塞推动而非破坏）",
    "gravity-block-duping": "重力方块复制（沙/砂砾/混凝土粉末/铁砧等可被活塞推动）",
}

_flags = {key: True for key in FEATURES}


def enabled(name: str) -> bool:
    return _flags.get(name, True)


def set_feature(name: str, value: bool) -> None:
    if name in _flags:
        _flags[name] = bool(value)


def apply_config(config: dict) -> list[str]:
    """从 server.properties 配置 dict 应用开关，返回被关闭的开关名。"""
    disabled = []
    for key in FEATURES:
        value = config.get(key, True)
        _flags[key] = bool(value)
        if not _flags[key]:
            disabled.append(key)
    return disabled


def disabled_features() -> list[str]:
    return [key for key, value in _flags.items() if not value]


def reset() -> None:
    for key in _flags:
        _flags[key] = True
