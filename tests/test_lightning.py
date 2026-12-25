import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from network.server import MinecraftServer
from rs_harness import S, World
from world import lightning
from world.biomes import BIOME_NAME_TO_ID
from world.entities import LightningBoltEntity


class LightningEntityTests(unittest.TestCase):
    def test_expires_after_lifetime(self):
        bolt = LightningBoltEntity(entity_id=1, x=0.0, y=64.0, z=0.0)
        server = SimpleNamespace()
        for _ in range(4):
            bolt.tick(server)
        self.assertFalse(bolt.alive)

    def test_kind_maps_to_verified_type_id(self):
        from handlers.play.entities import ENTITY_TYPE_IDS
        bolt = LightningBoltEntity(entity_id=1, x=0.0, y=64.0, z=0.0)
        self.assertEqual(ENTITY_TYPE_IDS[bolt.kind], 64)


class _Rng:
    """randrange returns the given values (then 1: no strike); choice takes the last one."""

    def __init__(self, *values):
        self.values = list(values)
        self.asked = []

    def randrange(self, n):
        self.asked.append(n)
        return self.values.pop(0) if self.values else 1

    @staticmethod
    def choice(items):
        return items[-1]


class TargetTests(unittest.TestCase):
    """ServerLevel.tickChunk / findLightningTargetAround. The world is a stone floor at y 63."""

    def setUp(self):
        self.w = World(native=False)
        self.server = self.w.server
        self.server.weather = "thunder"
        self.player = SimpleNamespace(x=100.0, y=64.0, z=100.0, gamemode="survival", loaded_chunks={(0, 0)})
        self.server.get_online_players = lambda: [self.player]

    def mob(self, x, y, z):
        mob = SimpleNamespace(kind="mob", x=x, y=y, z=z, alive=True, profile={"height": 0.9})
        self.w.entities.append(mob)
        return mob

    def target(self, x=8, z=8):
        return lightning.strike_target(self.server, x, z, 0, _Rng())

    def test_one_in_100000_per_chunk(self):
        self.player.x = self.player.z = 0.0
        self.player.loaded_chunks = {(0, 0), (1, 0), (20, 0)}           # the last is out of range
        rng = _Rng(1, 0)
        (x, y, z), = lightning.natural_strikes(self.server, 0, rng)
        self.assertEqual(rng.asked, [100000, 100000])
        self.assertEqual((x >> 4, y, z >> 4), (1, 64, 0))               # on the surface

    def test_a_spectator_alone_ticks_no_chunks(self):
        self.player.x = self.player.z = 0.0
        self.player.gamemode = "spectator"
        self.assertEqual(lightning.natural_strikes(self.server, 0, _Rng(0)), [])

    def test_lands_on_the_highest_block(self):
        self.w.set(8, 90, 8, S("oak_leaves"))
        self.assertEqual(self.target(), (8, 91, 8))
        self.w.set(8, 100, 8, S("water"))
        self.assertEqual(self.target(), (8, 101, 8))

    def test_prefers_exposed_mobs_and_players_near_the_column(self):
        self.mob(12.5, 64.0, 8.5)                                       # 4 blocks away
        self.assertEqual(self.target(), (8, 64, 8))
        self.mob(10.5, 64.0, 6.5)
        self.assertEqual(self.target(), (10, 64, 6))
        self.player.x, self.player.y, self.player.z = 7.5, 80.0, 8.5    # any height above the surface
        self.assertEqual(self.target(), (7, 80, 8))

    def test_ignores_covered_and_dead_ones(self):
        self.w.set(10, 70, 6, S("stone"))
        self.mob(10.5, 64.0, 6.5)
        self.mob(8.5, 64.0, 8.5).alive = False
        self.player.__dict__.update(x=8.5, y=64.0, z=8.5, _dead=True)
        self.assertEqual(self.target(), (8, 64, 8))

    def test_a_rod_beats_mobs(self):
        self.mob(8.5, 64.0, 8.5)
        self.w.set(2, 64, 2, S("lightning_rod"))
        self.assertEqual(self.target(), (2, 65, 2))

    def test_no_strike_on_a_mob_under_glass(self):
        """Glass lets the sky light through, but it does not rain below it."""
        self.player.x = self.player.z = 0.0
        for x in range(16):
            for z in range(16):
                self.w.poke(x, 66, z, S("glass"))
        for x in range(1, 16, 3):
            for z in range(1, 16, 3):
                self.mob(x + 0.5, 64.0, z + 0.5)
        self.assertTrue(lightning._can_see_sky(self.server, 1, 64, 1, 0))
        self.assertEqual(lightning.natural_strikes(self.server, 0, _Rng(0)), [])

    def test_only_where_it_rains(self):
        self.player.x = self.player.z = 0.0
        blocks = self.w.storage.load_generated_chunk(0, 0)
        for biome, y, strikes in (("plains", 64, 1), ("ocean", 64, 1), ("desert", 64, 0), ("badlands", 64, 0),
                                  ("snowy_plains", 64, 0), ("taiga", 64, 1), ("taiga", 200, 0)):
            with self.subTest(biome=biome, y=y):
                biomes = [[BIOME_NAME_TO_ID["minecraft:" + biome]] * 64] * 24
                self.w.storage.load_generated_chunk_with_biomes = lambda cx, cz, b=biomes: (blocks, b)
                if y > 64:
                    for x in range(16):
                        for z in range(16):
                            self.w.poke(x, y - 1, z, S("stone"))
                self.assertEqual(len(lightning.natural_strikes(self.server, 0, _Rng(0))), strikes)


class StrikeTests(unittest.IsolatedAsyncioTestCase):
    async def strike(self, weather):
        """Damaged players and mobs, and the bolts, of a tick in which lightning strikes (8, 64, 8)."""
        def at(x, y, z, **more):
            return SimpleNamespace(x=x, y=y, z=z, gamemode="survival", profile={"height": 0.9}, **more)
        near, high, far, creative = (at(5.3, 64.0, 8.5), at(8.5, 72.9, 8.5), at(8.5, 73.1, 8.5), at(8.5, 64.0, 8.5))
        creative.gamemode = "creative"
        mob, far_mob = at(11.7, 64.0, 8.5), at(12.0, 64.0, 8.5)
        bolts = []

        def create_lightning(*pos):
            bolts.append(LightningBoltEntity(1, *pos))
            return bolts[-1]
        server = SimpleNamespace(
            weather=weather, get_online_players=lambda: [near, high, far, creative],
            entity_manager=SimpleNamespace(create_lightning=create_lightning, of_kind=lambda _: [mob, far_mob]))
        server._strike_lightning = lambda *pos: MinecraftServer._strike_lightning(server, *pos)
        with patch("handlers.play.broadcast_entity_spawn", new=AsyncMock()), \
                patch("handlers.play._damage_player", new=AsyncMock()) as players, \
                patch("handlers.play.combat.damage_mob") as mobs, \
                patch("world.lightning.natural_strikes", return_value=[(8, 64, 8)]):
            await MinecraftServer._tick_lightning(server)
        hit = [call.args[0] for call in players.call_args_list] + [call.args[1] for call in mobs.call_args_list]
        return [(b.x, b.y, b.z) for b in bolts], hit, [near, high, mob]

    async def test_no_strike_when_not_thunder(self):
        self.assertEqual((await self.strike("rain"))[:2], ([], []))

    async def test_strike_hits_what_is_near(self):
        bolts, hit, expected = await self.strike("thunder")
        self.assertEqual(bolts, [(8.5, 64.0, 8.5)])
        self.assertEqual([id(e) for e in hit], [id(e) for e in expected])


if __name__ == "__main__":
    unittest.main()
