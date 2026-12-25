#!/usr/bin/env python3
"""Time the game ticks of a real server with one real client connected.

    python3 tools/bench_ticks.py [scenario ...] [--profile] [--world DIR] [--view 8]

Starts MinecraftServer in this process and a small client in a second process, which reads every packet and
answers keep-alives. Each scenario prints the tick times, the time spent in the phases of a tick and, for TNT,
how long every charge waited for its explosion after the fuse had run out.
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import gc
import logging
import os
import pstats
import random
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


async def client(port: int):
    """Log in as a 1.21.1 client, then read (and drop) everything."""
    import uuid
    from protocol.data_types import read_varint, write_string, write_uuid, write_varint
    from protocol.packet import pack_packet, read_packet_async
    reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=1 << 24)
    threshold = -1

    def send(packet_id, payload=b""):
        writer.write(pack_packet(packet_id, payload, threshold))

    send(0x00, write_varint(767) + write_string("127.0.0.1") + port.to_bytes(2, "big") + write_varint(2))
    send(0x00, write_string("Bench") + write_uuid(uuid.UUID(int=7)))
    state = "login"
    while True:
        packet_id, payload = await read_packet_async(reader, threshold)
        if state == "login" and packet_id == 0x03:
            threshold = read_varint(payload, 0)[0]
        elif state == "login" and packet_id == 0x02:
            send(0x03)
            state = "configuration"
        elif state == "configuration" and packet_id == 0x03:
            send(0x03)
            state = "play"
        elif state == "play" and packet_id == 0x26:         # Keep Alive
            send(0x18, payload)


class Bench:
    PHASES = ("_tick_players", "_process_world_effects", "_tick_entity_interactions", "_tick_entity_sync",
              "_tick_redstone", "_tick_fluids", "_tick_lightning")

    def __init__(self, server):
        self.server = server
        self.ticks: list[float] = []
        self.phases: dict[str, float] = defaultdict(float)
        self.waits: list[float] = []
        self.explosions = 0
        self.saves = 0
        self.collections: list[float] = []
        gc.callbacks.append(self._collected)
        run = server._run_tick

        async def timed(*args):
            start = time.perf_counter()
            await run(*args)
            self.ticks.append(time.perf_counter() - start)
        server._run_tick = timed
        for name in self.PHASES:
            self._time_async(server, name)
        self._time_sync(server.entity_manager, "tick", "entities")
        import world.explosion as explosion
        import world.random_ticks as random_ticks
        self._time_async(random_ticks, "tick", "random ticks")
        storage = server.world_storage
        save = storage.save_generated_chunk

        def counted(*args, **kwargs):
            self.saves += 1
            return save(*args, **kwargs)
        storage.save_generated_chunk = counted

        queue, explode = server.queue_explosion, explosion.explode
        queued: dict = {}

        def note(x, y, z, *args, **kwargs):
            queued[(x, y, z)] = time.perf_counter()
            return queue(x, y, z, *args, **kwargs)

        async def exploded(srv, x, y, z, *args, **kwargs):
            result = await explode(srv, x, y, z, *args, **kwargs)
            self.explosions += 1
            started = queued.pop((x, y, z), None)
            if started is not None:
                self.waits.append(time.perf_counter() - started)
            return result
        server.queue_explosion = note
        explosion.explode = exploded

    def _collected(self, phase, info):
        if phase == "start":
            self._gc_start = time.perf_counter()
        else:
            self.collections.append(time.perf_counter() - self._gc_start)

    def _time_async(self, owner, name, label=None):
        inner = getattr(owner, name)

        async def timed(*args, **kwargs):
            start = time.perf_counter()
            try:
                return await inner(*args, **kwargs)
            finally:
                self.phases[label or name.removeprefix("_tick_").strip("_")] += time.perf_counter() - start
        setattr(owner, name, timed)

    def _time_sync(self, owner, name, label):
        inner = getattr(owner, name)

        def timed(*args, **kwargs):
            start = time.perf_counter()
            try:
                return inner(*args, **kwargs)
            finally:
                self.phases[label] += time.perf_counter() - start
        setattr(owner, name, timed)

    def reset(self):
        self.started = time.perf_counter()
        self.ticks.clear()
        self.phases.clear()
        self.waits.clear()
        self.collections.clear()
        self.explosions = self.saves = 0

    def report(self, name: str, wall: float):
        ticks = sorted(self.ticks)
        if not ticks:
            print(f"{name}: no tick finished in {wall:.1f}s")
            return
        at = lambda share: ticks[min(len(ticks) - 1, int(len(ticks) * share))] * 1000
        print(f"\n== {name}: {len(ticks)} ticks in {wall:.1f}s ({len(ticks) / wall:.1f} TPS), {self.saves} chunk saves, "
              f"{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB peak")
        print(f"   tick ms: mean {sum(ticks) / len(ticks) * 1000:.1f}  p50 {at(.5):.1f}  p95 {at(.95):.1f}  "
              f"p99 {at(.99):.1f}  max {ticks[-1] * 1000:.1f}")
        top = sorted(self.phases.items(), key=lambda item: -item[1])[:7]
        print("   ms per tick: " + "  ".join(f"{label} {spent / len(ticks) * 1000:.2f}" for label, spent in top))
        if self.collections:
            print(f"   garbage collection: {len(self.collections)} runs, {sum(self.collections) * 1000:.0f} ms, "
                  f"longest {max(self.collections) * 1000:.0f} ms")
        if self.explosions:
            waits = sorted(self.waits) or [0.0]
            print(f"   {self.explosions} explosions, {self.explosions / wall:.0f}/s; fuse end to explosion: "
                  f"mean {sum(waits) / len(waits) * 1000:.0f} ms, max {waits[-1] * 1000:.0f} ms")


def ground(server, x: int, z: int) -> int:
    from world.editing import get_world_block
    y = 200
    while y > -60 and not get_world_block(server, x, y, z):
        y -= 1
    return y


async def ticks(server, count: int):
    end, limit = len(server.bench.ticks) + count, time.monotonic() + 20
    while len(server.bench.ticks) < end and time.monotonic() < limit:
        await asyncio.sleep(0.02)


async def idle(server, player):
    await ticks(server, 200)


async def tnt(server, player, size=(10, 5, 10)):
    """A box of TNT on the ground 24 blocks from the player; the middle one is lit."""
    from handlers.play.blocks import _broadcast_multi_block_changes
    from world.chunk_io import BLOCK_NAME_TO_DEFAULT_STATE
    from world.editing import fill_box_detailed
    x0, z0 = int(player.x) + 24, int(player.z)
    y0 = ground(server, x0, z0) + 1
    x1, y1, z1 = x0 + size[0] - 1, y0 + size[1] - 1, z0 + size[2] - 1
    _, _, changes = fill_box_detailed(server, x0, y0, z0, x1, y1, z1, BLOCK_NAME_TO_DEFAULT_STATE["minecraft:tnt"])
    await _broadcast_multi_block_changes(server, changes)
    await ticks(server, 5)
    server.bench.reset()
    server.entity_manager.create_tnt((x0 + x1) / 2, y1 + 1, (z0 + z1) / 2, fuse=1)
    limit = time.monotonic() + 45
    while time.monotonic() < limit:
        await ticks(server, 2)
        if (not server.entity_manager.of_kind("tnt") and not server._pending_explosions
                and not getattr(server, "_explosion_tasks", None)):
            break
    else:
        left = len(server.entity_manager.of_kind("tnt"))
        print(f"   not finished after 45 s: {left} primed TNT and "
              f"{len(getattr(server, '_explosion_tasks', ()))} explosions waiting")


async def smalltnt(server, player):
    await tnt(server, player, (3, 3, 3))


async def redstone(server, player):
    """Forty observer clocks, each driving a lamp."""
    from world.chunk_io import BLOCK_KEY_TO_STATE_ID, BLOCK_NAME_TO_DEFAULT_STATE
    from world.editing import set_world_block

    def observer(facing):
        return BLOCK_KEY_TO_STATE_ID[("minecraft:observer", (("facing", facing), ("powered", "false")))]
    lamp = BLOCK_NAME_TO_DEFAULT_STATE["minecraft:redstone_lamp"]
    for i in range(40):
        x, y, z = int(player.x) - 30 + i % 8 * 3, 150 + i // 8 * 3, int(player.z)
        set_world_block(server, x, y, z, observer("east"))
        set_world_block(server, x + 1, y, z, observer("west"))
        set_world_block(server, x, y + 1, z, lamp)
    server.bench.reset()
    await ticks(server, 200)


async def mobs(server, player):
    """A hundred mobs around the player."""
    rng = random.Random(3)
    made = []
    for i in range(100):
        x, z = int(player.x) + rng.randint(-40, 40), int(player.z) + rng.randint(-40, 40)
        made.append(server.entity_manager.create_mob(x + .5, ground(server, x, z) + 1, z + .5,
                                                     ("cow", "pig", "sheep", "zombie")[i % 4]))
    server.bench.reset()
    await ticks(server, 200)
    for mob in made:
        mob.alive = False


async def digging(server, player):
    """A block broken every tick."""
    from handlers.play.blocks import _broadcast_multi_block_changes
    from world.editing import set_world_block
    rng = random.Random(4)
    for _ in range(100):
        x, z = int(player.x) + rng.randint(-20, 20), int(player.z) + rng.randint(-20, 20)
        y = ground(server, x, z)
        set_world_block(server, x, y, z, 0)
        await _broadcast_multi_block_changes(server, [(x, y, z, 0)])
        await ticks(server, 1)


SCENARIOS = {f.__name__: f for f in (idle, digging, redstone, mobs, smalltnt, tnt)}


async def main(options):
    from commands import CommandManager, register_all_vanilla_commands
    from config import DEFAULT_CONFIG
    from network.server import MinecraftServer
    folder = tempfile.mkdtemp(prefix="pymc-bench-")
    os.chdir(folder)
    if options.world and Path(options.world).is_dir():
        shutil.copytree(options.world, "world")
    config = dict(DEFAULT_CONFIG)
    config.update({"server-ip": "127.0.0.1", "server-port": 0, "level-seed": "12345", "online-mode": False,
                   "view-distance": options.view, "gamemode": "creative", "plugins-directory": "no-plugins",
                   "mods-directory": "no-mods", "permissions-file": os.path.join(folder, "permissions.json")})
    server = MinecraftServer(config, config_path=os.path.join(folder, "server.properties"))
    server.command_manager = CommandManager(server)
    register_all_vanilla_commands(server.command_manager)
    start = time.perf_counter()
    task = asyncio.create_task(server.start())
    await asyncio.wait_for(server.wait_until_ready(), 120)
    print(f"server ready after {time.perf_counter() - start:.1f}s")
    port = server._server.sockets[0].getsockname()[1]
    child = subprocess.Popen([sys.executable, str(ROOT / "tools" / "bench_ticks.py"), "--client", str(port)], cwd=ROOT)
    try:
        start = time.perf_counter()
        wanted = (2 * options.view + 1) ** 2
        while True:
            players = server.get_online_players()
            if players and len(players[0].loaded_chunks) >= wanted:
                break
            if time.perf_counter() - start > 60:
                print("the chunks did not all arrive")
                break
            await asyncio.sleep(0.1)
        player = server.get_online_players()[0]
        print(f"{len(player.loaded_chunks)} chunks sent after {time.perf_counter() - start:.1f}s")
        server.bench = Bench(server)
        await ticks(server, 40)
        for name in options.scenarios or SCENARIOS:
            random.seed(1)
            server.bench.reset()
            profile = cProfile.Profile() if options.profile else None
            if profile:
                profile.enable()
            await SCENARIOS[name](server, player)
            if profile:
                profile.disable()
            server.bench.report(name, time.perf_counter() - server.bench.started)
            if profile:
                pstats.Stats(profile).sort_stats("tottime").print_stats(options.lines)
        kinds = Counter(entity.kind for entity in server.entity_manager.list_entities())
        print("\nentities left:", dict(kinds))
    finally:
        child.kill()
        server.request_stop()
        await asyncio.wait_for(task, 60)
        await server.stop()
        if options.world and not Path(options.world).exists():
            shutil.copytree("world", options.world, ignore=shutil.ignore_patterns("session.lock"))
        os.chdir(ROOT)
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", help=", ".join(SCENARIOS))
    parser.add_argument("--profile", action="store_true", help="print the functions that took longest")
    parser.add_argument("--lines", type=int, default=20)
    parser.add_argument("--view", type=int, default=8, help="view distance")
    parser.add_argument("--world", help="copy of the world to start from; written there when it does not exist")
    parser.add_argument("--client", type=int, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.client:
        try:
            asyncio.run(client(arguments.client))
        except (ConnectionError, asyncio.IncompleteReadError, EOFError):
            pass
    else:
        logging.basicConfig(level=logging.WARNING)
        asyncio.run(main(arguments))
