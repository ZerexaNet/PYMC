"""Llamas and what they spit (vanilla 1.21.1 Llama, TraderLlama, LlamaSpit)."""

import random
import types
import unittest
import uuid
from unittest import mock

from protocol.data_types import write_varint
from tests import test_horses
from tests.test_horses import OPEN_HORSE, PASSENGERS
from tests.test_pathfinding import Server as Field, state
from world import animals, arrows, horse, llama, riding, spawning, spit, wolf
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.snbt import number


class Handling(test_horses.Riding):
    """With the clients: hands, menus and saves"""

    def llama(self, kind="llama", strength=3, **values):
        mob = self.horse(kind, **values)
        mob.llama.strength = strength
        return mob

    def test_riding_tames_it_but_does_not_steer_it(self):
        conn = self.player()
        mob = self.llama()
        self.click(conn, mob)
        self.assertIs(conn.vehicle, mob)
        self.assertEqual(len(self.packets(conn, PASSENGERS)), 1)
        mob.yaw = 90.0                              # it looks west, the rider sits behind the middle
        riding._seat(mob, conn)
        self.assertAlmostEqual(conn.x, mob.x + 0.3)
        self.assertAlmostEqual(conn.y, mob.y + 0.77)
        mob.temper = 30
        with mock.patch.object(horse._rng, "randrange", lambda n: 0):
            self.tick(4)
        self.assertTrue(mob.tame)
        self.assertFalse(mob.steered)

    def test_food(self):
        conn = self.player("hay_block", 9)
        mob = self.llama()
        mob.set_health(5.0)
        self.click(conn, mob)
        self.assertEqual((mob.health, mob.temper, self.slot(conn)), (15.0, 6, ("hay_block", 8)))
        for _ in range(8):
            self.click(conn, mob)
        self.assertEqual(mob.temper, 30)            # Llama.getMaxTemper
        self.assertIsNone(conn.vehicle)
        mob.tame, mob.temper = True, 0
        conn.inventory_obj.set_slot(0, ItemStack("minecraft:hay_block", 1))
        mob.set_health(mob.max_health)
        self.click(conn, mob)
        self.assertEqual(mob.in_love, 600)
        self.assertEqual(mob.mouth_open, 0)

    def test_the_chest_is_as_big_as_it_is_strong(self):
        for strength in (1, 5):
            conn = self.player("chest", 1)
            mob = self.llama(strength=strength, owner=conn)
            self.click(conn, mob)
            self.assertEqual(len(mob.saddlebags.items), 2 + 3 * strength)
            conn.sneaking = True
            self.click(conn, mob)
            self.assertEqual(self.packets(conn, OPEN_HORSE)[0][1:2], write_varint(strength))

    def test_carpets_instead_of_a_saddle_and_armor(self):
        conn = self.player("red_carpet", 2)
        mob = self.llama(owner=conn)
        self.click(conn, mob)
        self.assertEqual(mob.saddlebags.items[1].item_id, "minecraft:red_carpet")
        self.assertEqual(self.slot(conn), ("red_carpet", 1))
        for slot, item, fits in ((0, "saddle", False), (1, "iron_horse_armor", False), (1, "moss_carpet", False),
                                 (1, "white_carpet", True)):
            self.assertEqual(horse.may_place(mob.saddlebags, slot, "minecraft:" + item), fits, item)
        self.assertFalse(horse.may_place(horse.Saddlebags("horse"), 1, "minecraft:white_carpet"))
        from handlers.play.combat import _after_armor
        self.assertEqual(_after_armor(mob, 10.0, "minecraft:player_attack"), 10.0)
        version = mob.equipment_version
        self.tick()
        self.assertEqual(mob.equipment_version, version + 1)

    def test_shift_puts_on_one_carpet_of_a_stack(self):
        from world.inventory_interactions import _click_shift
        conn = self.player()
        conn.sneaking = True
        mob = self.llama(owner=conn)
        self.click(conn, mob)
        conn.inventory_obj.set_slot(3, ItemStack("minecraft:red_carpet", 64))
        _click_shift(conn, conn._open_window_id, ("player", 3))
        self.assertEqual((mob.saddlebags.items[1].count, conn.inventory_obj.get_slot(3).count), (1, 63))

    def test_it_does_not_rear_or_graze(self):
        conn = self.player("stick", 1)
        mob = self.llama()
        self.click(conn, mob)                       # a wild one only complains
        with mock.patch.object(horse._rng, "randrange", lambda n: 0):
            self.tick(30)
        self.assertEqual((mob.rearing, mob.grazing), (0, 0))

    def test_breeding(self):
        conn = self.player("hay_block", 9)
        for kinds in (("llama", "llama"), ("llama", "trader_llama"), ("trader_llama", "trader_llama")):
            with self.subTest(kinds=kinds):
                self.manager.entities.clear()
                self.manager._by_kind.clear()
                pair = [self.llama(kind, 5, owner=conn, x=2.0 + k) for k, kind in enumerate(kinds)]
                for mob in pair:
                    mob.coat = 2
                    self.click(conn, mob)
                self.tick(90)
                child, = self.babies()
                self.assertEqual((child.mob_type, child.coat), (kinds[0], 2))
                self.assertIn(child.llama.strength, range(1, 6))

    def test_entity_data_and_nbt(self):
        from handlers.play.entities import build_mob_data
        conn = self.player()
        mob = self.llama("trader_llama", 4, owner=conn)
        mob.coat, mob.llama.stays = 3, 700
        horse.set_chest(mob, True)
        mob.saddlebags.items[13] = ItemStack("minecraft:dirt", 3)
        self.assertTrue(build_mob_data(mob).endswith(b"\x11\x00\x02\x12\x08\x01\x13\x01\x04\x14\x01\x03\xff"))
        tag = save(mob)
        self.assertEqual((number(tag["Strength"]), number(tag["Variant"]), number(tag["DespawnDelay"])), (4, 3, 700))
        load_mob(copy := self.mob("trader_llama"), tag)
        self.assertEqual((copy.llama.strength, copy.coat, copy.llama.stays), (4, 3, 700))
        self.assertEqual((len(copy.saddlebags.items), copy.saddlebags.items[13].count), (14, 3))
        load_mob(copy, {"Strength": 99, "Variant": -4})
        self.assertEqual((copy.llama.strength, copy.coat), (5, 0))

    def test_trader_llamas_leave_unless_they_are_tame(self):
        conn = self.player()
        wild, tame, plain = self.llama("trader_llama"), self.llama("trader_llama", owner=conn), self.llama()
        for mob in (wild, tame, plain):
            mob.llama.stays = 3
        self.tick(4)
        self.assertEqual([m.alive for m in (wild, tame, plain)], [False, True, True])

    def test_what_they_are_born_with(self):
        group, rng = {}, random.Random(3)
        herd = [self.mob("llama") for _ in range(300)]
        for mob in herd:
            spawning.finalize_spawn(mob, rng, group, self.server)
        self.assertEqual(len({mob.coat for mob in herd}), 1)
        strengths = [mob.llama.strength for mob in herd]
        self.assertEqual(set(strengths), {1, 2, 3, 4, 5})
        self.assertLess(sum(s > 3 for s in strengths), 15)
        self.assertTrue(all(15.0 <= mob.max_health <= 30.0 and mob.health == mob.max_health for mob in herd))

    def test_death_messages(self):
        from handlers.play.join import resolve_damage_source
        kind, message = resolve_damage_source(types.SimpleNamespace(username="Steve", uuid=str(uuid.UUID(int=1))), "llama的口水")
        self.assertEqual(kind, "minecraft:spit")
        self.assertIn("entity.minecraft.llama", str(message))


# the tests of the horses do not run again here
for _name in [name for name in dir(test_horses.Riding) if name.startswith("test_") and name not in Handling.__dict__]:
    setattr(Handling, _name, None)


class Spitting(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (horse, animals, llama, arrows, wolf):
            module._rng.seed(5)
        self.events = []

    def llama(self, x=0.5, z=0.5, kind="llama", **values):
        mob = self.server.mob(kind, x, z)
        mob.invulnerable = False
        for key, value in values.items():
            setattr(mob.llama if hasattr(mob.llama, key) else mob, key, value)
        return mob

    def player(self, x, z):
        conn = self.server.player(x, z)
        conn.uuid, conn.health, conn.sneaking = str(uuid.UUID(int=1)), 20.0, False
        return conn

    def tick(self, count=1, until=None):
        for k in range(count):
            self.manager.tick()
            self.events += self.manager.mob_events
            self.manager.mob_events = []
            if until is not None and until():
                return k + 1
        return count

    def spits(self):
        return self.manager.of_kind("llama_spit")

    def hits(self, kind="spit_hit"):
        return [event for event in self.events if event[0] == kind]

    def test_one_spit_for_one_hit(self):
        mob, conn = self.llama(), self.player(8.5, 0.5)
        llama.hurt(mob, self.server, conn)
        self.assertEqual(self.tick(100, self.spits), 41)        # RangedAttackGoal: 40 ticks after it began
        first, = self.spits()
        self.assertIs(first.owner, mob)
        self.tick(40)
        self.assertIsNone(mob.prey)
        self.assertIn(conn, [event[2] for event in self.hits()])
        self.events.clear()
        self.tick(100)
        self.assertEqual(self.hits(), [])

    def test_hit_again_while_it_aims(self):
        mob, conn = self.llama(), self.player(8.5, 0.5)
        llama.hurt(mob, self.server, conn)
        self.tick(10)
        llama.hurt(mob, self.server, conn)
        seen = set()
        for _ in range(120):
            self.tick()
            seen |= {one.entity_id for one in self.spits()}
        self.assertEqual(len(seen), 2)

    def test_it_spits_at_its_owner_as_well_but_runs_from_creative_players(self):
        conn = self.player(8.5, 0.5)
        mob = self.llama(tame=True, owner=uuid.UUID(conn.uuid))
        llama.hurt(mob, self.server, conn)
        self.assertIs(mob.prey, conn)
        other = self.llama(z=5.5)
        conn.gamemode = "creative"
        llama.hurt(other, self.server, conn)
        self.assertIsNone(other.prey)
        self.tick(5)
        self.assertIsNotNone(other.panic_to)

    def test_wild_wolves_get_spat_at(self):
        mob = self.llama()
        near, far = self.server.mob("wolf", 6.5, 0.5), self.server.mob("wolf", 14.5, 0.5)
        near.ai_enabled = far.ai_enabled = False
        near.tame = True
        self.tick(100)
        self.assertIsNone(mob.prey)
        near.tame = False
        self.tick(150)
        self.assertIs(mob.prey, near)
        self.assertGreater(len({id(event[1]) for event in self.hits()}), 1)     # it does not stop after one

    def test_wolves_keep_away_from_strong_llamas(self):
        pack = []
        for strength, z in ((5, 0.5), (0, 200.5)):
            self.llama(0.5, z, strength=strength, ai_enabled=False)
            pack.append(self.server.mob("wolf", 5.5, z))
        with mock.patch.object(wolf._rng, "randrange", lambda n: n - 1):
            self.tick(60)
        self.assertGreater(abs(pack[0].x - 0.5), 12.0)
        tame = self.server.mob("wolf", 5.5, 0.5)
        tame.tame = True
        self.tick(20)
        self.assertIsNone(tame.flees_from)

    def test_how_it_flies(self):
        one = spit.SpitEntity(900, 0.5, 70.0, 0.5)
        one.vx = 1.0
        self.manager.add_entity(one)
        self.tick(2)
        self.assertAlmostEqual(one.x, 0.5 + 1.0 + 0.99)
        self.assertAlmostEqual(one.y, 70.0 - 0.06)
        self.assertEqual(one.metadata["mob_type"], "llama_spit")

    def test_what_stops_it(self):
        for block, event in (("stone", True), ("water", False), ("short_grass", False)):
            with self.subTest(block=block):
                self.server.fill((3, 64, -3), (5, 75, 3), block)
                self.events.clear()
                one = spit.SpitEntity(900, 0.5, 70.0, 0.5)
                one.vx = 1.0
                self.manager.add_entity(one)
                self.tick(8)
                self.assertFalse(one.alive)
                self.assertLess(one.x, 5.5)
                self.assertEqual(len(self.hits("spit_block")), int(event))

    def test_baby_llamas_spit_from_lower(self):
        conn = self.player(8.5, 0.5)
        mob = self.llama()
        animals.set_age(mob, -24000)
        one = spit.spit_at(mob, conn, self.server)
        self.assertAlmostEqual(one.y, mob.y + 1.7765 * 0.535 - 0.1)


if __name__ == "__main__":
    unittest.main()
