"""Pandas (vanilla 1.21.1 Panda)."""

import asyncio
import random
import unittest
import uuid
from collections import Counter
from unittest import mock

from tests import test_animals
from tests.test_pathfinding import Server as Field, state
from world import animals, fleeing, fox, mob_equipment, panda, parrot, spawning, wolf
from world.entity_nbt import load_mob, save
from world.inventory import ItemStack
from world.mob_equipment import MAIN


def held(mob):
    stack = mob_equipment.item(mob, MAIN)
    return None if stack is None else (stack.item_id.removeprefix("minecraft:"), stack.count)


def bamboo():
    return state("bamboo", age="0", leaves="none", stage="0")


class Handling(test_animals.Base):
    def panda(self, main="normal", hidden="normal", **values):
        one = self.mob("panda", **values)
        one.panda.main, one.panda.hidden = main, hidden
        panda._apply_genes(one)
        return one

    def setUp(self):
        super().setUp()
        for module in (panda, animals, wolf, parrot):
            module._rng.seed(5)

    def test_genes(self):
        kinds = {("brown", "normal"): "normal", ("brown", "brown"): "brown", ("weak", "brown"): "normal",
                 ("lazy", "brown"): "lazy", ("normal", "lazy"): "normal", ("weak", "weak"): "weak"}
        for (main, hidden), kind in kinds.items():
            self.assertEqual(self.panda(main, hidden).panda.kind, kind)
        rng = random.Random(1)
        found = Counter(panda.random_gene(rng) for _ in range(16000))
        for gene, share in (("lazy", 1), ("worried", 1), ("playful", 1), ("aggressive", 1), ("weak", 5), ("brown", 2), ("normal", 5)):
            self.assertAlmostEqual(found[gene] / 1000, share, delta=0.3, msg=gene)

    def test_weak_and_lazy_ones(self):
        usual, weak, lazy = self.panda(), self.panda("weak", "weak"), self.panda("lazy")
        self.assertEqual([(m.health, m.max_health) for m in (usual, weak, lazy)], [(20.0, 20.0), (10.0, 10.0), (20.0, 20.0)])
        self.assertAlmostEqual(lazy.profile["speed"] / usual.profile["speed"], (0.07 / 0.15) ** 2, places=5)

    def test_children_get_a_gene_of_each(self):
        first, second = self.panda("lazy", "lazy"), self.panda("brown", "brown")
        found = Counter()
        for _ in range(600):
            child = animals.offspring(first, second, self.server)
            found[frozenset((child.panda.main, child.panda.hidden))] += 1
        self.assertGreater(found[frozenset(("lazy", "brown"))], 540)
        self.assertGreater(len(found), 1)           # 1 in 32 changes

    def test_feeding(self):
        conn = self.player("bamboo", 10)
        one = self.panda()
        self.click(conn, one)
        self.assertGreater(one.in_love, 0)
        self.assertFalse(one.panda.sitting)
        self.click(conn, one)                       # once in love it eats
        self.assertEqual((one.panda.sitting, one.panda.eating, held(one)), (True, 1, ("bamboo", 1)))
        self.click(conn, one)                       # one at a time
        self.assertEqual(self.slot(conn), ("bamboo", 8))
        cub = self.panda(age=-12000)
        self.click(conn, cub)
        self.assertEqual(cub.age, -12000 + 60 * 20)
        self.assertEqual(self.slot(conn), ("bamboo", 7))

    def test_it_swaps_what_it_held(self):
        conn = self.player("bamboo", 10)
        one = self.panda(age=100)
        mob_equipment.set_item(one, MAIN, ItemStack("minecraft:cake", 1))
        self.click(conn, one)
        self.assertEqual((held(one), self.items()), (("bamboo", 1), [("cake", 1)]))

    def test_a_click_turns_it_over(self):
        conn = self.player()
        one = self.panda("lazy")
        one.panda.on_back = True
        self.click(conn, one)
        self.assertFalse(one.panda.on_back)

    def test_spawn_egg(self):
        conn = self.player("panda_spawn_egg", 1)
        one = self.panda("playful", "playful")
        self.click(conn, one)
        cub, = self.babies()
        self.assertEqual(cub.mob_type, "panda")
        self.assertIsNone(self.slot(conn))

    def test_entity_data_and_nbt(self):
        from handlers.play.entities import build_mob_data
        one = self.panda("aggressive", "weak")
        one.panda.sitting, one.panda.eating, one.panda.unhappy = True, 40, 7
        self.assertTrue(build_mob_data(one).endswith(
            b"\x11\x01\x20\x12\x01\x00\x13\x01\x01\x14\x00\x06\x15\x00\x05\x16\x00\x08\xff"))
        tag = save(one)
        self.assertEqual((tag["MainGene"], tag["HiddenGene"], tag["CanPickUpLoot"].value), ("aggressive", "weak", 1))
        load_mob(copy := self.mob("panda"), tag)
        self.assertEqual((copy.panda.main, copy.panda.hidden), ("aggressive", "weak"))
        load_mob(weak := self.mob("panda"), save(self.panda("weak", "weak")))
        self.assertEqual((weak.max_health, weak.health), (10.0, 10.0))

    def test_spawning(self):
        self.assertTrue(spawning.can_spawn("passive", "panda", 0, 0, state("grass_block")))
        self.assertFalse(spawning.can_spawn("passive", "panda", 0, 0, state("stone")))
        group, rng = {}, random.Random(2)
        pack = [self.mob("panda") for _ in range(400)]
        for one in pack:
            spawning.finalize_spawn(one, rng, group, self.server)
        self.assertAlmostEqual(len(self.babies()), 80, delta=25)
        self.assertEqual({one.panda.main for one in pack}, set(panda.GENES))

    def test_it_drops_bamboo(self):
        from handlers.play.combat import damage_mob
        damage_mob(self.server, self.panda(), 100.0)
        self.assertEqual(self.items(), [("bamboo", 1)])


class Wild(unittest.TestCase):
    def setUp(self):
        self.server = Field()
        self.manager = self.server.entity_manager
        for module in (panda, animals, wolf, fleeing, parrot, fox):
            module._rng.seed(3)
        self.events = []

    def panda(self, x=0.5, z=0.5, main="normal", hidden="normal", **values):
        one = self.server.mob("panda", x, z)
        one.invulnerable, one.panda.main, one.panda.hidden = False, main, hidden
        panda._apply_genes(one)
        for key, value in values.items():
            animals.set_age(one, value) if key == "age" else setattr(one.panda if hasattr(one.panda, key) else one, key, value)
        return one

    def player(self, x, z):
        conn = self.server.player(x, z)
        conn.uuid, conn.health, conn.sneaking = str(uuid.UUID(int=1)), 20.0, False
        return conn

    def item(self, name, x, z, count=1):
        item = self.manager.create_item(x, 64.0, z, "minecraft:" + name, count)
        item.pickup_delay = 0
        return item

    def items(self):
        return sorted((e.metadata["item_name"].removeprefix("minecraft:"), e.metadata["count"]) for e in self.manager.of_kind("item"))

    def run_ticks(self, count, until=lambda: False):
        for n in range(count):
            self.manager.tick()
            self.events += self.manager.mob_events
            self.manager.mob_events = []
            if until():
                return n
        return None

    def sounds(self):
        return [event[2].removeprefix("entity.panda.") for event in self.events if event[0] == "sound"]

    def test_it_fetches_bamboo_and_eats_all_of_it(self):
        one = self.panda()
        self.item("bamboo", 5.5, 0.5, 3)
        self.assertIsNotNone(self.run_ticks(400, lambda: held(one) == ("bamboo", 3)))
        self.assertEqual(self.items(), [])
        with mock.patch.object(panda, "_goes_on", lambda mob: True):
            self.assertIsNotNone(self.run_ticks(5, lambda: one.panda.sitting))
            x = one.x
            self.assertIsNotNone(self.run_ticks(3000, lambda: held(one) is None))
        self.assertEqual((one.x, one.panda.sitting, one.panda.eating), (x, False, 0))
        self.assertIn("eat", self.sounds())

    def test_it_drops_the_rest_when_it_gets_up(self):
        one = self.panda()
        mob_equipment.set_item(one, MAIN, ItemStack("minecraft:bamboo", 1))
        self.run_ticks(3)
        self.assertTrue(one.panda.sitting and one.panda.rests)
        with mock.patch.object(panda, "_goes_on", lambda mob: False):
            self.run_ticks(2)
        self.assertEqual((one.panda.sitting, held(one), self.items()), (False, None, [("bamboo", 1)]))
        self.assertGreaterEqual(one.panda.rests_at - one.age_ticks, 198)

    def test_it_leaves_other_things(self):
        one = self.panda()
        self.item("stick", 0.5, 0.5)
        self.server.gamerules = {"mobGriefing": False}
        self.item("bamboo", 0.5, 0.5)
        self.run_ticks(40)
        self.assertIsNone(held(one))

    def test_no_love_without_bamboo(self):
        pair = [self.panda(x) for x in (0.5, 3.5)]
        for one in pair:
            one.in_love = 600
        self.run_ticks(100)
        self.assertEqual(self.sounds().count("cant_breed"), 4)
        self.assertFalse(any(one.partner for one in pair))
        self.server.blocks[(4, 65, 5)] = bamboo()
        self.assertIsNotNone(self.run_ticks(300, lambda: len(self.manager.of_kind("mob")) == 3))

    def test_it_bites_once(self):
        conn = self.player(1.5, 0.5)
        one = self.panda()
        panda.hurt(one, self.server, conn)
        self.run_ticks(100)
        self.assertEqual([e[0] for e in self.events].count("bite"), 1)
        self.assertIsNone(one.prey)
        self.assertFalse(one.panda.did_bite)

    def test_aggressive_ones_go_on_and_help(self):
        conn = self.player(1.5, 0.5)
        one, calm, angry = self.panda(), self.panda(-3.5), self.panda(-3.5, 3.5, "aggressive")
        panda.hurt(one, self.server, conn)
        self.assertEqual([m.prey for m in (one, calm, angry)], [conn, None, conn])
        self.run_ticks(300)
        self.assertGreater(sum(e[0] == "bite" and e[1] is angry for e in self.events), 3)

    def test_bamboo_calms_it(self):
        conn = self.player(4.5, 0.5)
        one = self.panda(main="aggressive")
        panda.hurt(one, self.server, conn)
        one.panda.got_bamboo = True
        self.run_ticks(2)
        self.assertIsNone(one.prey)

    def test_worried_ones_keep_away_and_hide_from_thunder(self):
        self.player(4.5, 0.5)
        one, calm = self.panda(main="worried"), self.panda(0.5, 4.5)
        self.run_ticks(60)
        self.assertLess(one.x, -2.0)
        self.assertGreater(calm.x, -2.0)
        self.server.weather = "thunder"
        self.run_ticks(2)
        x = one.x
        self.run_ticks(60)
        self.assertEqual((one.panda.sitting, calm.panda.sitting, one.x), (True, False, x))
        self.server.weather = "clear"
        self.run_ticks(2)
        self.assertFalse(one.panda.sitting)

    def test_lazy_ones_lie_down(self):
        one = self.panda(main="lazy")
        self.assertIsNotNone(self.run_ticks(4000, lambda: one.panda.on_back))
        x = one.x
        self.run_ticks(50)
        self.assertEqual(one.x, x)
        self.assertIsNotNone(self.run_ticks(20000, lambda: not one.panda.on_back))

    def test_a_cub_rolls(self):
        one = self.panda(age=-20000, yaw=-90.0)
        one.panda.rolling = 1
        heights = []
        for _ in range(40):
            self.run_ticks(1)
            heights.append(one.y)
        self.assertEqual(one.panda.rolling, 0)
        self.assertAlmostEqual(one.x, 0.5 + 0.1 * 29, delta=0.35)
        self.assertGreater(max(heights), 64.3)

    def test_playful_ones_roll(self):
        for main, rolls in (("playful", True), ("normal", False)):
            one = self.panda(main=main)
            self.assertEqual(self.run_ticks(1500, lambda: one.panda.rolling) is not None, rolls)
            one.alive = False

    def test_a_sneeze_makes_the_adults_jump(self):
        cub, near, far, sits = self.panda(age=-20000), self.panda(4.5), self.panda(20.5), self.panda(-4.5)
        sits.panda.sitting = True
        mob_equipment.set_item(sits, MAIN, ItemStack("minecraft:bamboo", 1))
        cub.panda.sneezing = 1
        self.assertEqual(self.run_ticks(40, lambda: not cub.panda.sneezing), 20)
        self.run_ticks(2)
        self.assertEqual([m.y > 64.2 for m in (cub, near, far, sits)], [False, True, False, False])
        self.assertEqual([s for s in self.sounds() if "sneeze" in s], ["pre_sneeze", "sneeze"])

    def test_the_slime_ball(self):
        cub = self.panda(age=-20000)
        with mock.patch.object(panda._rng, "randrange", lambda *n: 0):
            panda._sneezed(cub, self.server)
        self.assertEqual(self.items(), [("slime_ball", 1)])

    def test_bamboo_in_the_hand_wakes_it(self):
        conn = self.player(5.5, 0.5)
        one = self.panda()
        mob_equipment.set_item(one, MAIN, ItemStack("minecraft:bamboo", 1))
        self.run_ticks(3)
        with mock.patch.object(animals, "_tempting_players", lambda server: [(conn, {"minecraft:bamboo"})]):
            self.run_ticks(100)
        self.assertGreater(one.x, 2.0)


if __name__ == "__main__":
    unittest.main()
