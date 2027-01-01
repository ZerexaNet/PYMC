"""
Vanilla-accurate redstone for PyMC (see core.py for the update model).

RedstoneEngine keeps the interface the server already uses (tick,
on_block_change, on_player_interact, get_visual_updates,
drain_pending_effects) on top of the vanilla Level port.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from functools import lru_cache

from .core import (
    AIR, DIRECTIONS, Level, UPDATE_ALL, UPDATE_CLIENTS, UPDATE_KNOWN_SHAPE, name_of, prop, props_of, rel,
    with_props,
)

logger = logging.getLogger("PyMC.红石")


class _Registry(dict):
    def __missing__(self, key):
        from .blocks import DEFAULT
        return DEFAULT

    def get(self, key, default=None):
        value = dict.get(self, key)
        if value is None:
            from .blocks import DEFAULT
            return DEFAULT if default is None else default
        return value


@lru_cache(maxsize=1)
def registry() -> _Registry:
    from .blocks import build_registry
    return _Registry(build_registry())


INTERACTIVE = {"minecraft:lever", "minecraft:repeater", "minecraft:comparator", "minecraft:note_block",
               "minecraft:redstone_wire"}


def is_redstone_block(block_name: str) -> bool:
    """Blocks whose right-click the redstone engine handles."""
    return block_name in INTERACTIVE or block_name.endswith("_button")


class RedstoneEngine:
    TICKS_FILE = "pymc_scheduled_ticks.json"

    def __init__(self, server):
        self.server = server
        self.level = Level(server)
        self.level.blocks = registry()
        self.visual_updates: list = []
        self.pending_effects: list = []
        self._load_ticks()

    # ------------------------------------------------------- failed updates

    ERROR_LOG_INTERVAL = 1.0        # seconds; a failing clock must not flood the log
    _errors_logged = 0
    _next_error_log = 0.0
    _actor = None                   # (block pos, entity) while an entity uses that block: its game events

    @contextmanager
    def _step(self, pos=None, entity=None):
        """One call into the engine, started by ``entity`` at ``pos``. An exception ends its update chain (see Level._skip_failed):
        it is logged, the blocks already set stay, and the server goes on."""
        self._actor = (pos, entity)
        try:
            yield
        except Exception as error:
            self.level.update_failed(pos, error)
        finally:
            self._finish_step()
            self._actor = None

    @property
    def update_errors(self) -> int:
        """Block updates that raised since the engine was created."""
        return self.level.update_errors

    def _last_error(self):
        """(position, exception or message) of the last failed update."""
        return self.level.last_error

    def _log_errors(self):
        total = self.update_errors
        if total == self._errors_logged or time.monotonic() < self._next_error_log:
            return
        pos, error = self._last_error()
        logger.error(f"方块更新出错 {total - self._errors_logged} 次, 最后一次在 {pos}: {error!r}",
                     exc_info=error if isinstance(error, BaseException) else None)
        self._errors_logged = total
        self._next_error_log = time.monotonic() + self.ERROR_LOG_INTERVAL

    # ----------------------------------------------------------------- tick

    def tick(self):
        level = self.level
        level.game_time += 1
        with self._step():
            level.run_scheduled_ticks()
            level.run_block_events()
            level.tick_block_entities()

    def _finish_step(self):
        level = self.level
        self._log_errors()
        self._handle_effects()
        level.flush()
        changed, level.client_changes = level.client_changes, {}
        self.visual_updates.extend((x, y, z, s) for (x, y, z), s in changed.items())
        if changed:
            from ..fluids import notify
            notify(self.server, list(changed))
        if level.game_events:
            from .. import vibrations
            events, level.game_events = level.game_events, []
            vibrations.post_block_events(self.server, events, self._actor)

    # ------------------------------------------------------ external changes

    def on_block_change(self, x: int, y: int, z: int, old_block, new_block, by_player: bool = True,
                        flags: int = 3):
        """A block was set by something else (placing, breaking, commands, explosions).

        ``flags`` are vanilla Level.setBlock flags: neighbour updates (and the analog
        output update) only run with UPDATE_NEIGHBORS (1); shape updates run unless
        UPDATE_KNOWN_SHAPE (16) is set. Random ticks grow crops with flag 2."""
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        old = int(old_block or 0)
        state = level.get(pos)
        if old == state:
            return
        reg = registry()
        with self._step(pos):
            shaper = getattr(reg.get(name_of(state)), "placement_state", None)
            if shaper is not None and name_of(state) != name_of(old):
                # getStateForPlacement of wires/strings depends on the neighbours
                shaped = shaper(level, pos)
                if name_of(state) == "minecraft:redstone_wire":
                    shaped = with_props(shaped, power=prop(state, "power", "0"))
                level._write(pos, shaped)
                level.client_changes[pos] = shaped
                state = shaped
            reg.get(name_of(old)).on_remove(level, old, pos, state, False)
            if level.get(pos) == state:
                reg.get(name_of(state)).on_place(level, state, pos, old, False)
            if level.get(pos) == state:
                behaviour = reg.get(name_of(state))
                if flags & 1:
                    level.update_neighbors_at(pos, name_of(old))
                    if behaviour.has_analog_output(state):
                        level.update_neighbour_for_output_signal(pos, name_of(state))
                if not flags & 16:
                    reg.get(name_of(old)).update_indirect_neighbour_shapes(level, old, pos, UPDATE_CLIENTS, 511)
                    level.update_neighbour_shapes(state, pos, UPDATE_CLIENTS)
                    behaviour.update_indirect_neighbour_shapes(level, state, pos, UPDATE_CLIENTS, 511)
                placed_by = getattr(behaviour, "on_placed_by_player", None)
                if placed_by is not None and state and by_player:
                    placed_by(level, state, pos)

    def on_container_changed(self, x: int, y: int, z: int):
        level = self.level
        pos = (int(x), int(y), int(z))
        state = level.get(pos)
        with self._step(pos):
            level.update_neighbour_for_output_signal(pos, name_of(state))

    def on_player_interact(self, x: int, y: int, z: int, player) -> bool:
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        state = level.get(pos)
        name = name_of(state)
        if name == "minecraft:redstone_wire" and _holds_placeable_item(player):
            return False
        handled = True      # also after an error: the click is over
        with self._step(pos, player):
            handled = registry().get(name).use(level, state, pos, player)
        return handled

    def on_lightning_strike(self, x: int, y: int, z: int):
        """LightningBolt.powerLightningRod: the bolt struck the block at (x, y, z)."""
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        state = level.raw(pos)
        with self._step(pos):
            if state is not None:
                registry().get(name_of(state)).lightning_strike(level, state, pos)

    def on_sculk_activate(self, x: int, y: int, z: int, power: int, frequency: int) -> bool:
        """SculkSensorBlock.activate: a vibration arrived. False when the sensor was not inactive."""
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        state = level.raw(pos)
        activate = getattr(registry().get(name_of(state)), "activate", None) if state is not None else None
        done = False
        with self._step(pos):
            done = activate is not None and activate(level, state, pos, int(power), int(frequency))
        return bool(done)

    def on_shriek(self, x: int, y: int, z: int) -> bool:
        """SculkShriekerBlockEntity.shriek. False when it already shrieks."""
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        state = level.raw(pos)
        shriek = getattr(registry().get(name_of(state)), "shriek", None) if state is not None else None
        done = False
        with self._step(pos):
            done = shriek is not None and shriek(level, state, pos)
        return bool(done)

    def signal_at(self, x: int, y: int, z: int, direction: str) -> int:
        """Level.getSignal(pos, direction)"""
        self.level._chunks.clear()
        return self.level.get_signal((int(x), int(y), int(z)), direction)

    def on_entity_move(self, x: int, y: int, z: int, entity=None):
        """An entity is inside the block at (x, y, z): pressure plates."""
        level = self.level
        pos = (int(x), int(y), int(z))
        state = level.raw(pos)
        if state is None:
            return
        behaviour = registry().get(name_of(state))
        inside = getattr(behaviour, "entity_inside", None)
        if inside is not None:
            with self._step(pos, entity):
                inside(level, state, pos)

    def on_projectile_hit(self, x: int, y: int, z: int, power: int, ticks: int):
        """TargetBlock.onProjectileHit with the strength of the hit"""
        level = self.level
        pos = (int(x), int(y), int(z))
        level._chunks.clear()
        state = level.raw(pos)
        hit = getattr(registry().get(name_of(state)), "projectile_hit", None) if state is not None else None
        if hit is not None:
            with self._step(pos):
                hit(level, state, pos, int(power), int(ticks))

    def scan_chunk(self, chunk_x: int, chunk_z: int, chunk_blocks):
        """Block states carry all redstone state; nothing to scan."""

    # -------------------------------------------------------------- outputs

    def get_visual_updates(self) -> list:
        updates, self.visual_updates = self.visual_updates, []
        return updates

    def drain_pending_effects(self) -> list:
        effects, self.pending_effects = self.pending_effects, []
        return effects

    def drain_block_actions(self) -> list:
        actions, self.level.block_actions = self.level.block_actions, []
        return actions

    def _handle_effects(self):
        level = self.level
        effects, level.effects = level.effects, []
        for kind, payload in effects:
            if kind == "dispense":
                self._dispense(payload)
            else:
                self.pending_effects.append((kind, payload))

    def _dispense(self, payload):
        from ..block_behavior import container_manager
        from .core import VEC
        x, y, z = payload["pos"]
        container = container_manager.get_container(x, y, z)
        if container is None:
            return
        for index, stack in enumerate(container.items):
            if stack is None or stack.is_empty:
                continue
            item_name = stack.item_id
            dispensed = stack.copy()
            stack.count -= 1
            if stack.count <= 0:
                container.items[index] = None
            dx, dy, dz = VEC.get(payload.get("facing") or "north", (0, 0, -1))
            launched = False
            manager = getattr(self.server, "entity_manager", None)
            if manager is not None:
                from ..arrows import dispense, is_arrow
                if is_arrow(item_name) and payload.get("block") == "minecraft:dispenser":
                    entity, launched = dispense(self.server, (x, y, z), (dx, dy, dz), dispensed), True
                else:
                    entity = manager.create_item(x + 0.5 + dx * 0.7, y + 0.5 + dy * 0.7 - 0.15, z + 0.5 + dz * 0.7,
                                                 item_name=item_name, count=1, stack=dispensed)
                    entity.vx, entity.vy, entity.vz = dx * 0.2, 0.1 + dy * 0.2, dz * 0.2
                self.pending_effects.append(("entity_spawn", {"entity_id": entity.entity_id}))
            sound = {"pos": (x, y, z), "sound": "minecraft:block.dispenser.dispense"}
            if launched:
                sound |= {"sound": "minecraft:block.dispenser.launch", "pitch": 1.2}
            self.pending_effects.append(("sound", sound))
            self.level.update_neighbour_for_output_signal((x, y, z), payload.get("block", ""))
            return
        self.pending_effects.append(("sound", {"pos": (x, y, z), "sound": "minecraft:block.dispenser.fail"}))
        self.level.game_event((x, y, z), "block_activate")

    # ---------------------------------------------------------- persistence

    def _ticks_path(self):
        storage = getattr(self.server, "world_storage", None)
        if storage is None:
            return None
        return os.path.join(str(storage.world_dir), self.TICKS_FILE)

    def save(self):
        """Finish moving pistons and store pending block ticks (vanilla keeps them in the chunks)."""
        level = self.level
        for pos in list(level.moving_pistons):
            entity = level.moving_pistons.get(pos)
            if entity is not None:
                entity.final_tick(level)
        self._finish_step()
        path = self._ticks_path()
        if path is None:
            return
        data = {"ticks": [[list(pos), block, delay, priority] for pos, block, delay, priority in level.pending_ticks()],
                "comparators": [[list(pos), value] for pos, value in level.comparator_output.items() if value],
                "sculk": [[list(pos), value] for pos, value in level.sculk_frequency.items()]}
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(path + ".tmp", path)
        except OSError as e:
            logger.warning(f"Could not save scheduled redstone ticks: {e}")

    def _load_ticks(self):
        path = self._ticks_path()
        if path is None or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for pos, block, delay, priority in data.get("ticks", []):
            self.level.schedule_tick(tuple(pos), block, max(1, int(delay)), int(priority))
        for pos, value in data.get("comparators", []):
            self.level.comparator_output[tuple(pos)] = int(value)
        for pos, value in data.get("sculk", []):
            self.level.sculk_frequency[tuple(pos)] = int(value)

    def comparator_outputs(self) -> dict:
        return dict(self.level.comparator_output)

    def get_status(self) -> dict:
        return {"scheduled_ticks": len(self.level._tick_heap),
                "moving_pistons": len(self.level.moving_pistons)}


def _holds_placeable_item(player) -> bool:
    inventory = getattr(player, "inventory_obj", None)
    if inventory is None:
        return False
    held = inventory.get_held_item_from_slot(getattr(player, "selected_hotbar_slot", 0))
    if held is None or held.is_empty:
        return False
    from ..placement import block_for_item
    return block_for_item(held.item_id) is not None
