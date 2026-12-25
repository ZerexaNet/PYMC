import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from network.server import MinecraftServer


class FluidBroadcastTests(unittest.IsolatedAsyncioTestCase):
    async def test_tick_broadcasts_final_state_once_per_position(self):
        states = {(1, 2, 3): 5, (6, 7, 8): 9}
        fluids = SimpleNamespace(tick=lambda: None, changes=dict.fromkeys(states), get=states.get,
                                 effects=[("level_event", {"pos": (1, 2, 3), "event": 1501})])
        server = SimpleNamespace(fluid_system=fluids, flush_redstone_output=AsyncMock(), _redstone_effect=AsyncMock())
        broadcaster = AsyncMock()
        with patch("handlers.play.blocks._broadcast_multi_block_changes", broadcaster):
            await MinecraftServer._tick_fluids(server)

        broadcaster.assert_awaited_once_with(server, [(1, 2, 3, 5), (6, 7, 8, 9)])
        server._redstone_effect.assert_awaited_once()
        self.assertEqual((fluids.changes, fluids.effects), ({}, []))


if __name__ == "__main__":
    unittest.main()
