"""
漏斗计数器 (Carpet ``hopperCounters``, 非原版, 开关 ``hopper-counter`` 默认关闭)。

开启后, 指向羊毛的漏斗不再向前推送物品: 每次本该推送时 (冷却为 0、未被
锁定、漏斗非空), 漏斗里的全部物品按羊毛颜色计数并销毁, 然后照常进入
8 刻冷却 (Carpet HopperBlockEntity_counterMixin, ejectItems 开头)。判定在
C++ 引擎的漏斗里做 (native/vanilla/hopper.h, count_into_wool), 这里汇总并
提供 ``/counter`` 的输出 (Carpet HopperCounter / CounterCommand)。

16 个颜色各一个全局计数器, 所有玩家共享。计时从第一件物品进入时开始,
``reset`` 清空物品并从当前刻重新计时。
"""

from __future__ import annotations

import time

# DyeColor order (DyeColor.getId)
DYES = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
        "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black")


def game_time(server) -> int:
    """server.overworld().getGameTime()"""
    manager = getattr(server, "_time_manager", None)
    return int(getattr(manager, "age", 0)) if manager is not None else 0


class HopperCounter:
    def __init__(self, color: str):
        self.color = color
        self.counter: dict[str, int] = {}       # item id -> count, in first-seen order
        self.start_tick = -1
        self.start_millis = 0

    def add(self, now: int, item: str, count: int) -> None:
        if self.start_tick < 0:
            self.start_tick = now
            self.start_millis = int(time.time() * 1000)
        self.counter[item] = self.counter.get(item, 0) + count

    def reset(self, now: int) -> None:
        self.counter.clear()
        self.start_tick = now
        self.start_millis = int(time.time() * 1000)

    def total(self) -> int:
        return sum(self.counter.values())

    def format(self, now: int, realtime: bool = False, brief: bool = False) -> list[str]:
        """HopperCounter.format: one header line, then one line per item (most counted first)."""
        if realtime:
            ticks = max((int(time.time() * 1000) - self.start_millis) // 50, 1)
        else:
            ticks = max(now - self.start_tick, 1)
        if self.start_tick < 0:
            return [f"{self.color}: -, -/h, - min"] if brief else [f"{self.color} hasn't started counting yet"]
        total = self.total()
        minutes = ticks / (20.0 * 60.0)
        rt = " - real time" if realtime else ""
        if total == 0:
            if brief:
                return [f"{self.color}: 0, 0/h, {minutes:.1f} min"]
            return [f"No items for {self.color} yet ({minutes:.2f} min.{rt})"]
        if brief:
            return [f"{self.color}: {total}, {total * 72000 // ticks}/h, {minutes:.1f} min"]
        lines = [f"Items for {self.color} ({minutes:.2f} min{rt}), total: {total}, ({total * 72000.0 / ticks:.1f}/h):"]
        for item, count in sorted(self.counter.items(), key=lambda e: -e[1]):     # stable, like List.sort
            name = item[10:] if item.startswith("minecraft:") else item
            lines.append(f"- {name}: {count}, {count * 72000.0 / ticks:.1f}/h")
        return lines


COUNTERS: dict[str, HopperCounter] = {color: HopperCounter(color) for color in DYES}


def add(server, color_id: int, item: str, count: int) -> None:
    if 0 <= color_id < len(DYES) and count > 0:
        COUNTERS[DYES[color_id]].add(game_time(server), item, count)


def reset_all(server, fresh: bool = False) -> None:
    now = game_time(server)
    for counter in COUNTERS.values():
        counter.reset(now)
        if fresh:
            counter.start_tick = -1


def format_all(server, realtime: bool = False) -> list[str]:
    """HopperCounter.formatAll: every counter that has items, separated by blank lines."""
    now = game_time(server)
    lines: list[str] = []
    for counter in COUNTERS.values():
        part = counter.format(now, realtime)
        if len(part) > 1:
            if lines:
                lines.append("")
            lines.extend(part)
    return lines or ["No items have been counted yet."]
