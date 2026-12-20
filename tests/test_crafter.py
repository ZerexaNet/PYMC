"""Crafter: menu, disabled slots, redstone crafting and output (block audit 1f-4)."""

import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


class _CrafterBase(unittest.TestCase):
    native = False
    orientation = "south_up"                 # front faces +z

    def setUp(self):
        from world.block_behavior import container_manager
        self._saved = dict(container_manager.containers)
        container_manager.containers.clear()
        self.a = Auditor(native=self.native)
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.world_events = []
        import handlers.play.blocks as hb
        self._saved_we = hb._broadcast_world_event

        async def world_event(server, event, x, y, z, data=0):
            self.world_events.append((event, data))

        hb._broadcast_world_event = world_event
        self.a.put(self.server, *P, self.a.S("crafter", orientation=self.orientation))
        self.conn = self.a.conn(None, pos=(0.5, 64.0, -2.5))
        self.conn.uuid = uuid.uuid4()
        self.server.get_online_players = lambda: [self.conn]

    def tearDown(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        hb._broadcast_world_event = self._saved_we
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)

    # -- helpers
    @property
    def box(self):
        from world.block_behavior import container_manager
        return container_manager.get_or_create(*P, "crafter")

    def fill(self, *items):
        from world.inventory import ItemStack
        for slot, item in enumerate(items):
            if item:
                name, count = item if isinstance(item, tuple) else (item, 1)
                self.box.items[slot] = ItemStack("minecraft:" + name, count)

    def props(self, pos=P):
        return self.a.blocks_of[self.a.get(self.server, *pos)][1]

    def open(self):
        import handlers.play.blocks as hb
        self.a.run(hb._use_item_on(self.conn, self.server, 0, *P, 2, (0.5, 0.5, 0.0)))

    def click(self, slot, button=0, mode=0):
        from handlers.play import _handle_click_container
        from protocol.data_types import write_byte, write_short, write_varint
        from world.inventory import encode_slot_entry
        payload = b"".join((write_varint(self.conn._open_window_id), write_varint(0), write_short(slot),
                            write_byte(button), write_varint(mode), write_varint(0), encode_slot_entry(None)))
        self.a.run(_handle_click_container(self.conn, payload, self.server))

    def toggle(self, slot, enabled):
        from protocol.data_types import write_boolean, write_varint
        from world.crafter import handle_slot_state_changed
        payload = write_varint(slot) + write_varint(self.conn._open_window_id) + write_boolean(enabled)
        self.a.run(handle_slot_state_changed(self.conn, payload, self.server))

    def power(self, on=True, at=(0, 64, -1)):
        state = self.a.S("redstone_block") if on else 0
        old = self.a.get(self.server, *at)
        self.a.put(self.server, *at, state)
        self.server.redstone_engine.on_block_change(*at, old, state)

    def run_ticks(self, n):
        """Engine ticks; "craft" effects run as network/server.py runs them."""
        from world.crafter import craft
        for _ in range(n):
            self.server.redstone_engine.tick()
            for kind, payload in self.server.redstone_engine.drain_pending_effects():
                if kind == "craft":
                    self.a.run(craft(self.server, payload["pos"]))

    def dropped(self):
        return [(e.item_name, e.count) for e in self.entities if getattr(e, "kind", "") == "item"]


class CrafterMenuTests(_CrafterBase):

    def test_opens_the_crafter_menu(self):
        from protocol.packet_map import get_clientbound_packet
        from world.inventory_interactions import _window_contents
        self.open()
        self.assertIn(get_clientbound_packet(767, "open_screen"), self.conn.sent)
        self.assertEqual(len(_window_contents(self.conn, self.conn._open_window_id)), 46)

    def test_result_slot_shows_the_recipe(self):
        from world.inventory_interactions import _window_contents
        self.fill("oak_log")
        self.open()
        result = _window_contents(self.conn, self.conn._open_window_id)[45]
        self.assertEqual((result.item_id, result.count), ("minecraft:oak_planks", 4))
        self.click(45)                                  # display only
        self.assertTrue(self.conn.inventory_obj.carried_item is None or self.conn.inventory_obj.carried_item.is_empty)
        self.assertEqual(self.box.items[0].count, 1)

    def test_disabled_slots(self):
        from world.crafter import comparator_signal, is_disabled
        self.fill(None, "stick")
        self.open()
        self.toggle(0, False)
        self.toggle(1, False)                           # not empty: stays enabled
        self.assertTrue(is_disabled(self.box, 0))
        self.assertFalse(is_disabled(self.box, 1))
        self.assertEqual(comparator_signal(self.box), 2)    # one filled, one disabled
        # shift-click from the player's inventory skips the disabled slot
        from world.inventory import ItemStack
        self.conn.inventory_obj.set_slot(9, ItemStack("minecraft:cobblestone", 3))
        self.click(9, mode=1)
        self.assertIsNone(self.box.items[0])
        self.assertEqual(self.box.items[2].item_id, "minecraft:cobblestone")
        self.toggle(0, True)
        self.assertFalse(is_disabled(self.box, 0))

    def test_hoppers_spread_items(self):
        from world.crafter import can_place_item
        from world.inventory import ItemStack
        self.fill(("stick", 2), None, "stick")
        stick = ItemStack("minecraft:stick", 1)
        self.assertFalse(can_place_item(self.box, 0, stick))    # slot 1 is empty
        self.assertTrue(can_place_item(self.box, 1, stick))
        self.box.items[1] = ItemStack("minecraft:stick", 2)
        self.assertFalse(can_place_item(self.box, 0, stick))    # slot 2 holds fewer
        self.box.extra["disabled_slots"] = [3]
        self.assertFalse(can_place_item(self.box, 3, stick))

    def test_spectators_cannot_toggle(self):
        from world.crafter import is_disabled
        self.open()
        self.conn.gamemode = "spectator"
        self.toggle(4, False)
        self.assertFalse(is_disabled(self.box, 4))


class CrafterRedstoneTests(_CrafterBase):

    def test_pulse_crafts_and_shoots_the_result(self):
        self.fill(("oak_log", 2))
        self.power()
        self.assertEqual(self.props()["triggered"], "true")
        self.run_ticks(3)
        self.assertEqual(self.dropped(), [])
        self.run_ticks(1)                               # 4 ticks after the signal
        self.assertEqual(self.dropped(), [("minecraft:oak_planks", 4)])
        self.assertEqual(self.box.items[0].count, 1)
        self.assertIn((1049, 0), self.world_events)
        self.assertIn((2010, 3), self.world_events)    # Direction.SOUTH.get3DDataValue()
        self.assertEqual(self.props()["crafting"], "true")
        from world.crafter import tick_crafter
        for _ in range(6):
            self.a.run(tick_crafter(self.server, P, self.box))
        self.assertEqual(self.props()["crafting"], "false")
        self.run_ticks(8)                               # still powered: no second craft
        self.assertEqual(len(self.dropped()), 1)
        self.power(False)
        self.run_ticks(1)
        self.assertEqual(self.props()["triggered"], "false")

    def test_no_recipe_fails(self):
        self.fill("dirt")
        self.power()
        self.run_ticks(4)
        self.assertIn((1050, 0), self.world_events)
        self.assertEqual(self.box.items[0].count, 1)

    def test_result_goes_into_a_chest_in_front(self):
        from world.block_behavior import container_manager
        self.a.put(self.server, 0, 64, 1, self.a.S("chest"))
        chest = container_manager.get_or_create(0, 64, 1, "chest")
        self.fill("oak_log")
        self.power()
        self.run_ticks(4)
        self.assertEqual((chest.items[0].item_id, chest.items[0].count), ("minecraft:oak_planks", 4))
        self.assertEqual(self.dropped(), [])
        self.assertNotIn(1049, [e for e, _ in self.world_events])     # only shooting plays it
        self.assertIsNone(self.box.items[0])

    def test_remaining_items_are_shot_out(self):
        self.fill("milk_bucket", "milk_bucket", "milk_bucket", "sugar", "egg", "sugar", "wheat", "wheat", "wheat")
        self.power()
        self.run_ticks(4)
        self.assertEqual(sorted(self.dropped()), [("minecraft:bucket", 1)] * 3 + [("minecraft:cake", 1)])
        self.assertTrue(all(s is None for s in self.box.items))


class NativeCrafterRedstoneTests(CrafterRedstoneTests):
    native = True

    def setUp(self):
        from world.rs import native
        if native.load_library() is None:
            self.skipTest("native redstone library not available")
        super().setUp()


if __name__ == "__main__":
    unittest.main()
