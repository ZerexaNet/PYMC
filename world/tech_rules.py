"""
Toggleable technical-Minecraft behaviour ("生电特性").

Every rule defaults to what the vanilla 1.21.1 server does, so the default
server behaves exactly like vanilla (quasi-connectivity, 0-tick pistons and
TNT / rail / carpet duplication all work). A rule can be switched off to get
"fixed" behaviour, like Paper's ``allow-piston-duplication`` setting.

The values live in server.properties (``tech-*`` keys plus the vanilla
``max-chained-neighbor-updates``) and can be changed while the server runs
with ``/techrule <rule> <value>``. Both redstone engines read the same
values: the Python engine through ``Level.rules`` and the native (C++)
engine through ``vrs_set_rule``, which is pushed on start and on every
change, so switching a rule works the same with and without the C++ engine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("PyMC.生电")


@dataclass(frozen=True)
class Rule:
    name: str               # name used by /techrule
    config_key: str         # server.properties key
    default: object         # vanilla value (bool or int)
    native_id: int          # index understood by vrs_set_rule
    description: str


RULES: dict[str, Rule] = {rule.name: rule for rule in (
    Rule("quasiConnectivity", "tech-quasi-connectivity", True, 0,
         "准连接 (QC)：活塞、粘性活塞、发射器、投掷器也会被上方一格的充能激活 (BUD 的来源)"),
    Rule("zeroTickPistons", "tech-zero-tick-pistons", True, 1,
         "0t 活塞：伸出未完成时立刻收回 (快速收回)，粘性活塞会吐出方块；关闭后活塞要等推出完成才收回"),
    Rule("pistonDuplication", "tech-piston-duplication", True, 2,
         "活塞复制：推动过程中被点燃/破坏的方块仍被放到新位置 (TNT、铁轨、地毯复制机)"),
    Rule("maxChainedNeighborUpdates", "max-chained-neighbor-updates", 1000000, 3,
         "连锁方块更新上限 (原版 max-chained-neighbor-updates)：超过后跳过剩余更新 (更新跳过)；负数为不限"),
)}

CONFIG_DEFAULTS = {rule.config_key: rule.default for rule in RULES.values()}


def parse_value(rule: Rule, raw) -> object:
    """Convert user / config input to the rule's type; ValueError when invalid."""
    if isinstance(rule.default, bool):
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"{rule.name} 需要 true/false")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{rule.name} 需要整数") from None


class TechRules:
    """Current rule values plus listeners (the redstone engines) told about changes."""

    def __init__(self, config: dict | None = None):
        self.values: dict[str, object] = {name: rule.default for name, rule in RULES.items()}
        self._listeners: list = []
        self._config = config
        if config is not None:
            for name, rule in RULES.items():
                if rule.config_key in config:
                    try:
                        self.values[name] = parse_value(rule, config[rule.config_key])
                    except ValueError:
                        logger.warning(f"配置项 {rule.config_key} 无效，使用默认值 {rule.default}")

    def __getitem__(self, name: str):
        return self.values[name]

    def get(self, name: str, default=None):
        return self.values.get(name, default)

    def set(self, name: str, raw) -> object:
        rule = RULES[name]
        value = parse_value(rule, raw)
        self.values[name] = value
        if self._config is not None:
            self._config[rule.config_key] = value
        for listener in list(self._listeners):
            try:
                listener(name, value)
            except Exception:
                logger.exception(f"Applying rule {name} failed")
        return value

    def subscribe(self, listener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)


def rules_for(server) -> TechRules:
    """The server's rules (created on first use; tests use bare server stand-ins)."""
    rules = getattr(server, "tech_rules", None)
    if rules is None:
        rules = TechRules(getattr(server, "config", None) if isinstance(getattr(server, "config", None), dict) else None)
        try:
            server.tech_rules = rules
        except AttributeError:
            pass
    return rules
