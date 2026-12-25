"""Sculk shriekers (SculkShriekerBlockEntity) and the players' warning levels (WardenSpawnTracker).

world/vibrations.py calls try_shriek when a player steps on a shrieker or when the click of a sculk
sensor that a player set off arrives. The redstone engines keep it shrieking for 90 ticks and then
send "shrieker_respond", handled by respond().

There is no warden yet. At warning level 4 the shrieker therefore acts like vanilla when it finds no
place for the warden: it plays the reply sound. The level of a shriek that is under way when the
server stops is lost, so that shrieker does not respond.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

SHRIEKER = "minecraft:sculk_shrieker"
MAX_WARNING_LEVEL = 4
PLAYER_RANGE = 16.0                 # WardenSpawnTracker.PLAYER_SEARCH_RADIUS
DECREASE_INTERVAL = 12000
INCREASE_COOLDOWN = 200
DARKNESS_RANGE = 40.0
DARKNESS_TICKS = 260
DARKNESS_RENEW = 200                # only when at most this much of the effect is left
LEVEL_EVENT_SHRIEK = 3007
SOUND_SOURCE_HOSTILE = 5
REPLY_SOUNDS = {1: "minecraft:entity.warden.nearby_close", 2: "minecraft:entity.warden.nearby_closer",
                3: "minecraft:entity.warden.nearby_closest", 4: "minecraft:entity.warden.listening_angry"}


@dataclass
class WardenSpawnTracker:
    """How often the shriekers have warned a player lately (saved with the player)."""
    ticks_since_last_warning: int = 0
    warning_level: int = 0
    cooldown_ticks: int = 0

    def tick(self) -> None:
        if self.ticks_since_last_warning >= DECREASE_INTERVAL:
            self.warning_level = max(0, self.warning_level - 1)
            self.ticks_since_last_warning = 0
        else:
            self.ticks_since_last_warning += 1
        if self.cooldown_ticks > 0:
            self.cooldown_ticks -= 1

    def increase(self) -> None:
        if self.cooldown_ticks <= 0:
            self.ticks_since_last_warning = 0
            self.cooldown_ticks = INCREASE_COOLDOWN
            self.warning_level = min(MAX_WARNING_LEVEL, self.warning_level + 1)

    def copy_from(self, other: "WardenSpawnTracker") -> None:
        self.ticks_since_last_warning = other.ticks_since_last_warning
        self.warning_level = other.warning_level
        self.cooldown_ticks = other.cooldown_ticks

    def to_list(self) -> list[int]:
        return [self.ticks_since_last_warning, self.warning_level, self.cooldown_ticks]


def tracker_of(player) -> WardenSpawnTracker:
    tracker = getattr(player, "warden_spawn_tracker", None)
    if tracker is None:
        tracker = player.warden_spawn_tracker = WardenSpawnTracker()
    return tracker


def tick_trackers(server) -> None:
    """ServerPlayer.tick"""
    for player in server.get_online_players():
        tracker = getattr(player, "warden_spawn_tracker", None)
        if tracker is not None:         # one that was never warned has nothing to count
            tracker.tick()


def _center(pos) -> tuple[float, float, float]:
    return pos[0] + 0.5, pos[1] + 0.5, pos[2] + 0.5


def _players_within(server, pos, distance: float) -> list:
    center = _center(pos)
    return [p for p in server.get_online_players() if math.dist((p.x, p.y, p.z), center) < distance]


def try_warn(server, pos, player) -> int | None:
    """WardenSpawnTracker.tryWarn: the new warning level, or None while someone near is on cooldown.
    Everyone near gets the highest level among them."""
    nearby = [p for p in _players_within(server, pos, PLAYER_RANGE)
              if p.gamemode != "spectator" and not getattr(p, "_dead", False)]
    if player not in nearby:
        nearby.append(player)
    trackers = [tracker_of(p) for p in nearby]
    if any(t.cooldown_ticks > 0 for t in trackers):
        return None
    highest = max(trackers, key=lambda t: t.warning_level)
    highest.increase()
    for tracker in trackers:
        tracker.copy_from(highest)
    return highest.warning_level


def _can_respond(server, can_summon: bool) -> bool:
    return (can_summon and str(server.config.get("difficulty", "easy")).lower() != "peaceful"
            and bool(server.gamerules.get("doWardenSpawning", True)))


def try_shriek(server, pos, player) -> bool:
    """SculkShriekerBlockEntity.tryShriek"""
    from .chunk_io import STATE_ID_TO_BLOCK
    from .editing import get_world_block
    engine = getattr(server, "redstone_engine", None)
    name, props = STATE_ID_TO_BLOCK.get(get_world_block(server, *pos) or 0, ("minecraft:air", {}))
    if engine is None or player is None or name != SHRIEKER or props.get("shrieking") == "true":
        return False
    level = 0
    if _can_respond(server, props.get("can_summon") == "true"):
        level = try_warn(server, pos, player)
        if level is None:
            return False
    if not engine.on_shriek(*pos):
        return False
    server.__dict__.setdefault("_shrieker_levels", {})[pos] = level
    return True


async def respond(server, pos, can_summon: bool) -> None:
    """SculkShriekerBlockEntity.tryRespond"""
    pos = tuple(pos)
    level = server.__dict__.get("_shrieker_levels", {}).pop(pos, 0)
    if level <= 0 or not _can_respond(server, can_summon):
        return
    at = tuple(c + random.randint(-10, 10) for c in pos)
    await server.play_sound(at, REPLY_SOUNDS[level], 5.0, 1.0, SOUND_SOURCE_HOSTILE)
    await apply_darkness(server, pos)


async def apply_darkness(server, pos) -> None:
    """Warden.applyDarknessAround"""
    from handlers.play.effects import apply_effects, container_of
    from .effects import EffectInstance
    for player in _players_within(server, pos, DARKNESS_RANGE):
        if player.gamemode not in ("survival", "adventure"):
            continue
        active = container_of(player).get("darkness")
        if active is None or (not active.infinite and active.duration <= DARKNESS_RENEW - 1):
            await apply_effects(player, [EffectInstance("darkness", 0, DARKNESS_TICKS, False, False, False)])
