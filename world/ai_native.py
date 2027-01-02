# ============================================================
# PyMC - C++ native mob AI bridge
# ============================================================

import logging
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

from ._native_binary import is_runnable_native_binary
from ._native_downloader import ensure_native_binary

logger = logging.getLogger("pymc.ai_native")

TICK_COMMAND = b"T"
BATCH_COMMAND = b"B"
MOB_RECORD_FORMAT = "<8i11d"
REQUEST_HEADER_FORMAT = "<8i11dI"
PLAYER_FORMAT = "<3dB"
RESPONSE_HEADER_FORMAT = "<I"
RESPONSE_FORMAT = "<i4d4i3di"
RESPONSE_SIZE = struct.calcsize(RESPONSE_FORMAT)

MOB_TYPE_IDS = {
    "pig": 0,
    "cow": 1,
    "sheep": 2,
    "zombie": 3,
    "skeleton": 4,
    "creeper": 5,
    "spider": 6,
    "mooshroom": 1,
    "chicken": 0,           # same stroll as a pig
    "husk": 3,
    "zombie_villager": 3,
    "stray": 4,
    "bogged": 4,
}


def _find_native_binary() -> str | None:
    # Pick binary name based on current OS
    if os.name == "nt":
        binary_names = ["mob_ai.exe", "mob_ai"]
    else:
        binary_names = ["mob_ai", "mob_ai.exe"]
    compiled = globals().get("__compiled__")
    base_roots = [
        Path(__file__).resolve().parent.parent,
        Path(__file__).resolve().parent,
        Path.cwd(),
        Path(sys.argv[0]).resolve().parent,
        Path(compiled.containing_dir).resolve()
        if compiled is not None and hasattr(compiled, "containing_dir")
        else None,
        Path(sys.executable).resolve().parent,
    ]

    search_roots: list[Path] = []
    for root in base_roots:
        if root is None:
            continue
        current = root
        for _ in range(4):
            if current not in search_roots:
                search_roots.append(current)
            parent = current.parent
            if parent == current:
                break
            current = parent

    seen: set[Path] = set()
    candidates: list[Path] = []
    for root in search_roots:
        # Prefer source-tree artifacts first, then CMake install/build trees.
        for relative in (
            "native",
            "build/stage/native",
            "build/stage",
            "build",
            ".",
        ):
            base = root / relative
            for name in binary_names:
                candidate = (base / name).resolve()
                if candidate not in seen:
                    seen.add(candidate)
                    candidates.append(candidate)
        try:
            for pattern in (
                "mob_ai*",
                "native/mob_ai*",
                "build/stage/native/mob_ai*",
                "build/mob_ai*",
            ):
                for candidate in root.glob(pattern):
                    resolved = candidate.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        candidates.append(resolved)
        except Exception:
            pass

    for path in candidates:
        if is_runnable_native_binary(path):
            return str(path)

    # 本地未找到 — 尝试从 GitHub Release 自动下载
    logger.info(
        "本地未找到可用的 mob_ai 二进制，尝试从 GitHub Release 自动下载..."
    )
    downloaded = ensure_native_binary("mob_ai")
    if downloaded:
        try:
            if is_runnable_native_binary(Path(downloaded)):
                return downloaded
            logger.warning(
                f"下载的 {downloaded} 未通过 magic 校验，将使用 Python AI 回退"
            )
        except Exception as e:
            logger.warning(f"校验下载的二进制失败: {e}")
    return None


class NativeMobAiEngine:
    """Long-lived subprocess wrapper for native mob goal decisions."""

    def __init__(self, binary_path: str | None = None):
        self._binary_path = binary_path or _find_native_binary()
        self._process: subprocess.Popen | None = None
        self._disabled = False
        self._redownload_attempted = False
        if self._binary_path:
            self._start_process()
            # 启动失败时尝试重新下载
            if not self.available and not self._redownload_attempted:
                self._try_redownload_after_crash()
        else:
            logger.debug("未找到 mob_ai 原生 AI，将使用 Python AI 回退")

    def _try_redownload_after_crash(self) -> None:
        """子进程启动崩溃后，自动从 GitHub Release 重新下载二进制。"""
        self._redownload_attempted = True
        logger.warning(
            "mob_ai 启动失败，可能是本地二进制损坏或缺少 DLL。"
            " 尝试从 GitHub Release 重新下载最新版..."
        )
        new_path = ensure_native_binary("mob_ai", force_redownload=True)
        if not new_path:
            logger.error(
                "无法从 GitHub 下载新版 mob_ai，将使用 Python AI 回退。"
                " 请手动从 https://github.com/ZerexaNet/PYMC/releases/latest "
                " 下载 mob_ai.exe 并替换 native/ 目录中的同名文件"
            )
            return

        logger.info(f"已下载/刷新 mob_ai: {new_path}")
        self._binary_path = new_path
        self._stop_process()
        self._start_process()
        if self.available:
            logger.info("重新下载后 mob_ai 启动成功")
        else:
            logger.error(
                "重新下载后 mob_ai 仍启动失败，将使用 Python AI 回退"
            )

    def _stop_process(self):
        """停止当前子进程。"""
        if self._process is not None:
            try:
                if self._process.stdin:
                    self._process.stdin.close()
                self._process.terminate()
                self._process.wait(timeout=3)
            except Exception:
                try:
                    self._process.kill()
                except Exception:
                    pass
            self._process = None

    @property
    def available(self) -> bool:
        return (
            not self._disabled
            and self._process is not None
            and self._process.poll() is None
        )

    def _start_process(self):
        if not self._binary_path or self._disabled:
            return
        try:
            self._process = subprocess.Popen(
                [self._binary_path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            time.sleep(0.03)
            exit_code = self._process.poll()
            if exit_code is not None:
                stderr_data = b""
                if self._process.stderr is not None:
                    try:
                        stderr_data = self._process.stderr.read() or b""
                    except Exception:
                        stderr_data = b""
                logger.warning(
                    "原生 AI 启动后退出 (code=%s): %s",
                    exit_code,
                    stderr_data.decode("utf-8", errors="replace").strip() or "无错误输出",
                )
                self._process = None
                self._disabled = True
                return
            logger.debug("原生 AI 子进程已启动 (PID: %s)", self._process.pid)
        except Exception as e:
            logger.warning("启动原生 AI 失败: %s", e)
            self._process = None
            self._disabled = True

    def _read_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self._process.stdout.read(n - len(data))
            if not chunk:
                raise RuntimeError("原生 AI 子进程无响应")
            data += chunk
        return data

    def _online_players(self, server):
        players = server.get_online_players()
        payload = bytearray()
        for player in players:
            attackable = 0 if player.gamemode in {"creative", "spectator"} else 1
            payload.extend(struct.pack(PLAYER_FORMAT, player.x, player.y, player.z, attackable))
        return players, payload

    @staticmethod
    def _mob_record(mob) -> bytes:
        """The fields of one mob (what a single 'T' request sends before the player list)."""
        return struct.pack(
            MOB_RECORD_FORMAT,
            MOB_TYPE_IDS[mob.mob_type],
            int(mob.entity_id),
            int(mob.age_ticks),
            int(mob.wander_cooldown),
            int(mob.attack_cooldown),
            int(mob.aggressive_ticks),
            int(mob.look_time),
            int(mob.target_x is not None and mob.target_z is not None),
            float(mob.x),
            float(mob.y),
            float(mob.z),
            float(mob.yaw),
            float(mob.pitch),
            float(mob.vx),
            float(mob.vy),
            float(mob.vz),
            float(mob.target_x) if mob.target_x is not None else 0.0,
            float(mob.target_y) if mob.target_y is not None else 0.0,
            float(mob.target_z) if mob.target_z is not None else 0.0,
        )

    def _ready(self, server) -> bool:
        if not self.available:
            self._start_process()
            if not self.available:
                return False
        return True

    def tick_mob(self, mob, server) -> bool:
        """One mob (the 'T' request). Prefer tick_batch(): one round trip for all mobs."""
        if mob.mob_type not in MOB_TYPE_IDS or not self._ready(server):
            return False
        players, players_payload = self._online_players(server)
        request = bytearray(TICK_COMMAND)
        request.extend(self._mob_record(mob))
        request.extend(struct.pack("<I", len(players)))
        request.extend(players_payload)
        return self._exchange(request, [mob], players) > 0

    def tick_batch(self, mobs, server) -> set:
        """All mobs in one round trip ('B': players once, one reply per mob).

        Returns the mobs whose replies were applied; the rest run the Python AI."""
        eligible = [mob for mob in mobs if mob.mob_type in MOB_TYPE_IDS]
        if not eligible or not self._ready(server):
            return set()
        players, players_payload = self._online_players(server)
        request = bytearray(BATCH_COMMAND)
        request.extend(struct.pack("<I", len(eligible)))
        request.extend(struct.pack("<I", len(players)))
        request.extend(players_payload)
        for mob in eligible:
            request.extend(self._mob_record(mob))
        done = set()                       # ids of the mobs whose reply was applied
        self._exchange(request, eligible, players, done)
        return done

    def _exchange(self, request, mobs, players, done=None) -> int:
        """Send a request and apply one reply per mob. Returns how many replies were applied."""
        applied = 0
        try:
            self._process.stdin.write(request)
            self._process.stdin.flush()
            for mob in mobs:
                header = self._read_exact(4)
                payload_size = struct.unpack(RESPONSE_HEADER_FORMAT, header)[0]
                if payload_size != RESPONSE_SIZE:
                    raise RuntimeError(f"原生 AI 响应长度异常: {payload_size}")
                payload = self._read_exact(payload_size)
                if self._apply_response(mob, payload, players):
                    applied += 1
                    if done is not None:
                        done.add(id(mob))
        except Exception as e:
            logger.warning("原生 AI tick 失败，回退到 Python AI: %s", e)
            self.shutdown()
            self._disabled = True
        return applied

    @staticmethod
    def _apply_response(mob, payload, players) -> bool:
        (
            ok,
            vx,
            vz,
            yaw,
            pitch,
            wander_cooldown,
            aggressive_ticks,
            look_time,
            out_has_target,
            out_target_x,
            out_target_y,
            out_target_z,
            target_player_index,
        ) = struct.unpack(RESPONSE_FORMAT, payload)
        if not ok:
            return False
        mob.vx = vx
        mob.vz = vz
        mob.yaw = yaw
        mob.pitch = pitch
        mob.wander_cooldown = max(0, int(wander_cooldown))
        mob.aggressive_ticks = max(0, int(aggressive_ticks))
        mob.look_time = max(0, int(look_time))
        if out_has_target:
            mob.target_x = out_target_x
            mob.target_y = out_target_y
            mob.target_z = out_target_z
        else:
            mob.target_x = mob.target_y = mob.target_z = None
        if 0 <= target_player_index < len(players):
            mob.target_username = players[target_player_index].username
        elif mob.profile.get("category") == "hostile":
            mob.target_username = None
        # the way there: world/pathfinding.py
        mob.strolling = bool(out_has_target) and target_player_index < 0 and mob.profile.get("category") != "hostile"
        # the binary has one speed per kind: apply the mob's own (movement_speed, baby zombies) while it walks
        factor = getattr(mob, "speed_factor", 1.0)
        if factor != 1.0 and (out_has_target or (mob.profile.get("category") == "hostile" and target_player_index >= 0)):
            mob.vx *= factor
            mob.vz *= factor
        return True

    def shutdown(self):
        if getattr(self, "_process", None):
            process = self._process
            try:
                if process.stdin:
                    process.stdin.close()
                process.wait(timeout=2)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
            finally:
                for pipe in (process.stdout, process.stderr):
                    try:
                        if pipe:
                            pipe.close()
                    except Exception:
                        pass
            self._process = None

    def __del__(self):
        self.shutdown()
