"""Block entity interactions (block audit 1e-2): sign text, chiseled bookshelves, decorated
pots, jukeboxes and lodestone compasses, and the Block Entity Data packets clients get."""

import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_audit import Auditor  # noqa: E402

P = (0, 64, 0)


class BlockEntityTests(unittest.TestCase):
    def setUp(self):
        from world.block_behavior import container_manager
        from world.block_entities import reset_index
        self._saved = dict(container_manager.containers)
        container_manager.containers.clear()
        reset_index()
        self.a = Auditor()
        self._ctx = self.a.patched()
        self._ctx.__enter__()
        self.server, self.entities = self.a.world()
        self.sounds, self.events, self.world_events = [], [], []

        async def play_sound(pos, sound, volume=1.0, pitch=1.0, category=4):
            self.sounds.append((sound, round(pitch, 3)))

        self.server.play_sound = play_sound
        import handlers.play.blocks as hb
        self._saved_we = hb._broadcast_world_event

        async def world_event(server, event, x, y, z, data=0):
            self.world_events.append((event, (x, y, z), data))

        hb._broadcast_world_event = world_event

    def tearDown(self):
        import handlers.play.blocks as hb
        from world.block_behavior import container_manager
        from world.block_entities import reset_index
        hb._broadcast_world_event = self._saved_we
        self._ctx.__exit__(None, None, None)
        container_manager.containers.clear()
        container_manager.containers.update(self._saved)
        reset_index()

    def conn(self, item=None, count=64, gamemode="survival", pos=(0.5, 64.0, -2.5), nbt=None):
        from world.inventory import ItemStack
        conn = self.a.conn(None, gamemode=gamemode, pos=pos)
        conn.uuid = uuid.uuid4()
        conn.loaded_chunks = {(0, 0)}
        if item:
            conn.inventory_obj.set_slot(0, ItemStack(item, count, nbt=nbt))
        self.server.get_online_players = lambda: [conn]
        return conn

    def use(self, conn, face=2, cursor=(0.5, 0.5, 0.0)):
        import handlers.play.blocks as hb
        conn.sent.clear()
        self.a.run(hb._use_item_on(conn, self.server, 0, *P, face, cursor))
        return conn

    def put(self, name, **props):
        self.a.put(self.server, *P, self.a.S(name, **props))

    def block(self):
        state = self.a.get(self.server, *P)
        return self.a.name_of(state).split(":")[1], self.a.props_of(state)

    def held(self, conn, slot=0):
        stack = conn.inventory_obj.get_slot(slot)
        return None if stack is None else (stack.item_id.split(":")[1], stack.count)

    def entity(self):
        from world.block_behavior import container_manager
        return container_manager.get_container(*P)

    # ------------------------------------------------------------ signs
    def update_sign(self, conn, lines, front=True):
        from protocol.data_types import write_boolean, write_position, write_string
        from world.block_entity_behaviors import handle_update_sign
        payload = write_position(*P) + write_boolean(front) + b"".join(write_string(l) for l in lines)
        self.a.run(handle_update_sign(conn, payload, self.server))

    def test_placing_a_sign_opens_the_front_editor_and_text_is_saved(self):
        from protocol.packet_map import get_clientbound_packet
        import handlers.play.blocks as hb
        conn = self.conn("minecraft:oak_sign", 1)
        self.a.run(hb._use_item_on(conn, self.server, 0, 0, 63, 0, 1, (0.5, 1.0, 0.5)))
        self.assertEqual(self.block()[0], "oak_sign")
        self.assertIn(get_clientbound_packet(767, "open_sign_entity"), conn.sent)
        conn.sent.clear()
        self.update_sign(conn, ["\u00a7cHello", "world", "", ""])
        sign = self.entity()
        self.assertEqual(sign.extra["front"]["messages"], ["Hello", "world", "", ""])
        self.assertEqual(conn.sent, [get_clientbound_packet(767, "tile_entity_data")])
        self.update_sign(conn, ["again", "", "", ""])        # the edit permission was used up
        self.assertEqual(sign.extra["front"]["messages"][0], "Hello")

    def test_other_players_cannot_edit_and_waxed_signs_refuse(self):
        self.put("oak_sign", rotation="0")
        owner = self.conn()
        self.use(owner, face=1, cursor=(0.5, 1.0, 0.5))
        other = self.conn()
        other.uuid = uuid.uuid4()
        self.update_sign(other, ["nope", "", "", ""])
        from world.block_entities import sign_side
        self.assertEqual(sign_side(self.entity(), True)["messages"][0], "")
        honey = self.conn("minecraft:honeycomb", 2)
        self.use(honey, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertTrue(self.entity().extra["waxed"])
        self.assertEqual(self.held(honey), ("honeycomb", 1))
        self.assertEqual(self.world_events, [(3003, P, 0)])
        empty = self.conn()
        self.use(empty, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(empty.sent, [])
        self.assertIn(("minecraft:block.sign.waxed_interact_fail", 1.0), self.sounds)

    def test_dye_and_glow_ink_need_text(self):
        from world.block_entities import ensure, sign_side
        self.put("oak_sign", rotation="0")                       # faces south: stand south to see the front
        conn = self.conn("minecraft:red_dye", 2, pos=(0.5, 64.0, 2.5))
        self.use(conn, face=1, cursor=(0.5, 1.0, 0.5))          # no text: the editor opens instead
        self.assertEqual(sign_side(self.entity(), True)["color"], "black")
        self.assertEqual(self.held(conn), ("red_dye", 2))
        sign_side(ensure(*P, "minecraft:oak_sign"), True)["messages"][0] = "hi"
        self.use(conn, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(sign_side(self.entity(), True)["color"], "red")
        self.assertEqual(self.held(conn), ("red_dye", 1))
        back = self.conn("minecraft:blue_dye", 1)               # from the north: the empty back side
        self.use(back, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(sign_side(self.entity(), True)["color"], "red")
        self.assertEqual(self.held(back), ("blue_dye", 1))
        glow = self.conn("minecraft:glow_ink_sac", 1, pos=(0.5, 64.0, 2.5))
        self.use(glow, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertTrue(sign_side(self.entity(), True)["glowing"])

    def test_facing_front_text(self):
        from world.block_entity_behaviors import is_facing_front_text
        conn = self.a.conn(None, pos=(0.5, 64.0, 3.5))
        # a standing sign with rotation 0 faces south: a player to the south sees the front
        self.assertTrue(is_facing_front_text(conn, "minecraft:oak_sign", {"rotation": "0"}, P))
        self.assertFalse(is_facing_front_text(conn, "minecraft:oak_sign", {"rotation": "8"}, P))
        self.assertTrue(is_facing_front_text(conn, "minecraft:oak_wall_sign", {"facing": "south"}, P))
        self.assertFalse(is_facing_front_text(conn, "minecraft:oak_wall_hanging_sign", {"facing": "north"}, P))

    def test_sign_block_entity_nbt(self):
        from protocol.nbt import decode_nbt
        from world.block_entities import BLOCK_ENTITY_TYPE_IDS, block_entity_data_payload, ensure, sign_side
        sign = ensure(*P, "minecraft:cherry_hanging_sign")
        sign_side(sign, True)["messages"] = ["a\"b", "", "", ""]
        payload = block_entity_data_payload(P, sign)
        self.assertEqual(payload[8], BLOCK_ENTITY_TYPE_IDS["hanging_sign"])
        tag = decode_nbt(payload, 9, with_name=False)[0]
        self.assertEqual(tag["front_text"]["messages"], ['"a\\"b"', '""', '""', '""'])
        self.assertEqual(tag["front_text"]["color"], "black")

    def test_chunk_sends_its_signs(self):
        from protocol.packet_map import get_clientbound_packet
        from world.block_entities import ensure, send_chunk_block_entities
        ensure(*P, "minecraft:oak_sign")
        ensure(1, 64, 0, "minecraft:jukebox")                    # nothing to sync for a jukebox
        conn = self.conn()
        self.a.run(send_chunk_block_entities(conn, 0, 0))
        self.assertEqual(conn.sent, [get_clientbound_packet(767, "tile_entity_data")])
        conn.sent.clear()
        self.a.run(send_chunk_block_entities(conn, 1, 0))
        self.assertEqual(conn.sent, [])

    def test_sign_text_survives_save_and_load(self):
        from world.block_behavior import ContainerData
        from world.block_entities import ensure, sign_side
        sign = ensure(*P, "minecraft:oak_sign")
        sign_side(sign, False)["messages"] = ["back", "", "", ""]
        sign.extra["waxed"] = True
        copy = ContainerData.from_dict(sign.to_dict())
        self.assertEqual(copy.extra, sign.extra)
        self.assertEqual(copy.items, [])

    # ------------------------------------------------------------ chiseled bookshelf
    def test_chiseled_bookshelf_slots(self):
        from world.block_entity_behaviors import bookshelf_slot
        self.assertEqual(bookshelf_slot("north", 2, (0.9, 0.9, 0.0)), 0)    # north face: u = 1 - x
        self.assertEqual(bookshelf_slot("north", 2, (0.1, 0.1, 0.0)), 5)
        self.assertEqual(bookshelf_slot("east", 5, (1.0, 0.7, 0.5)), 1)
        self.assertIsNone(bookshelf_slot("north", 3, (0.5, 0.5, 1.0)))
        self.put("chiseled_bookshelf", facing="north")
        conn = self.conn("minecraft:enchanted_book", 1)
        self.use(conn, face=2, cursor=(0.9, 0.9, 0.0))
        self.assertEqual(self.block()[1]["slot_0_occupied"], "true")
        self.assertIsNone(self.held(conn))
        self.assertEqual(self.sounds, [("minecraft:block.chiseled_bookshelf.insert.enchanted", 1.0)])
        self.use(conn, face=2, cursor=(0.9, 0.9, 0.0))                 # empty hand takes it back
        self.assertEqual(self.block()[1]["slot_0_occupied"], "false")
        self.assertEqual(self.held(conn), ("enchanted_book", 1))
        stone = self.conn("minecraft:stone", 1)
        self.use(stone, face=2, cursor=(0.9, 0.9, 0.0))                 # not a book: nothing
        self.assertEqual(self.block()[1]["slot_0_occupied"], "false")

    def test_chiseled_bookshelf_drops_books(self):
        import handlers.play.blocks as hb
        self.put("chiseled_bookshelf", facing="north")
        self.use(self.conn("minecraft:book", 3), face=2, cursor=(0.1, 0.1, 0.0))
        self.a.dig(self.server, P, "minecraft:diamond_axe")
        self.assertIn(("minecraft:book", 1), [(e.item_name, e.count) for e in self.entities])

    # ------------------------------------------------------------ decorated pot
    def test_decorated_pot_insert_and_fail(self):
        self.put("decorated_pot")
        self.server.block_actions.clear()
        conn = self.conn("minecraft:diamond", 3)
        self.use(conn)
        self.use(conn)
        self.assertEqual((self.entity().items[0].item_id, self.entity().items[0].count), ("minecraft:diamond", 2))
        self.assertEqual(self.held(conn), ("diamond", 1))
        self.assertEqual([a[2:] for a in self.server.block_actions], [(1, 0), (1, 0)])
        self.assertEqual(self.sounds[1], ("minecraft:block.decorated_pot.insert", round(0.7 + 0.5 * 2 / 64, 3)))
        other = self.conn("minecraft:emerald", 1)
        self.use(other)
        self.assertEqual(self.held(other), ("emerald", 1))
        self.assertEqual(self.server.block_actions[-1][2:], (1, 1))
        self.assertEqual(self.sounds[-1][0], "minecraft:block.decorated_pot.insert_fail")

    # ------------------------------------------------------------ jukebox
    def test_jukebox_plays_and_ejects(self):
        from protocol.gamedata import registry_index
        self.put("jukebox")
        conn = self.conn("minecraft:music_disc_cat", 1)
        self.use(conn, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(self.block()[1]["has_record"], "true")
        self.assertIsNone(self.held(conn))
        self.assertEqual(self.world_events, [(1010, P, registry_index("minecraft:jukebox_song")["minecraft:cat"])])
        self.use(conn, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(self.block()[1]["has_record"], "false")
        self.assertEqual(self.world_events[-1], (1011, P, 0))
        self.assertEqual([e.item_name for e in self.entities], ["minecraft:music_disc_cat"])
        stone = self.conn("minecraft:stone", 1)
        self.use(stone, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(self.block()[1]["has_record"], "false")

    def test_breaking_a_playing_jukebox_stops_it(self):
        self.put("jukebox")
        self.use(self.conn("minecraft:music_disc_13", 1), face=1, cursor=(0.5, 1.0, 0.5))
        self.a.dig(self.server, P, "minecraft:diamond_axe")
        self.assertEqual(self.world_events[-1], (1011, P, 0))
        self.assertIn("minecraft:music_disc_13", [e.item_name for e in self.entities])

    def test_jukebox_is_not_a_hopper_inventory(self):
        from world.block_behavior import container_view
        from world.block_entities import ensure
        ensure(*P, "minecraft:jukebox")
        self.assertIsNone(container_view(*P))

    # ------------------------------------------------------------ lodestone
    def test_lodestone_binds_compasses(self):
        from world.inventory import decode_slot_entry, encode_slot_entry
        self.put("lodestone")
        one = self.conn("minecraft:compass", 1)
        self.use(one, face=1, cursor=(0.5, 1.0, 0.5))
        stack = one.inventory_obj.get_slot(0)
        self.assertEqual(stack.nbt["lodestone_tracker"], {"dimension": "minecraft:overworld", "pos": [0, 64, 0],
                                                          "tracked": True})
        back, _ = decode_slot_entry(encode_slot_entry(stack))
        self.assertEqual(back.nbt["lodestone_tracker"], stack.nbt["lodestone_tracker"])
        many = self.conn("minecraft:compass", 3)
        self.use(many, face=1, cursor=(0.5, 1.0, 0.5))
        self.assertEqual(self.held(many), ("compass", 2))
        bound = [s for s in many.inventory_obj.slots if s is not None and "lodestone_tracker" in (s.nbt or {})]
        self.assertEqual([s.count for s in bound], [1])
        self.assertIn(("minecraft:item.lodestone_compass.lock", 1.0), self.sounds)


if __name__ == "__main__":
    unittest.main()
