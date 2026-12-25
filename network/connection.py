# ============================================================
# PyMC - 客户端连接管理
# 每个连接的客户端对应一个 Connection 实例
# ============================================================

import asyncio
import hashlib
import logging
import uuid
from enum import IntEnum
from protocol.packet import pack_packet, read_packet_async
from protocol.versions import NATIVE_PROTOCOL_VERSION, get_version_name

logger = logging.getLogger("PyMC.连接")


class ConnectionState(IntEnum):
    """连接协议状态。"""
    HANDSHAKE = 0       # 握手阶段
    STATUS = 1          # 状态查询 (服务器列表)
    LOGIN = 2           # 登录阶段
    CONFIGURATION = 3   # 配置阶段 (1.20.2+)
    PLAY = 4            # 游戏阶段


class Connection:
    """
    表示一个客户端连接。
    管理连接状态、数据包收发和压缩。
    """

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 server):
        self.reader = reader
        self.writer = writer
        self.server = server

        # 连接信息
        addr = writer.get_extra_info('peername')
        self.address = f"{addr[0]}:{addr[1]}" if addr else "未知"
        self.state = ConnectionState.HANDSHAKE
        self.compression_threshold = -1  # -1 表示未启用压缩

        # 协议版本信息
        self.protocol_version: int = NATIVE_PROTOCOL_VERSION
        self.mc_version: str = get_version_name(NATIVE_PROTOCOL_VERSION)
        self.version_handler = None  # Will be set after handshake

        # 玩家信息 (登录后设置)
        self.username: str = ""
        self.uuid: uuid.UUID = uuid.UUID(int=0)
        self.entity_id: int = 0

        # 玩家位置
        self.x: float = 0.0
        self.y: float = 100.0  # 出生点高度
        self.z: float = 0.0
        self.yaw: float = 0.0
        self.pitch: float = 0.0
        self.on_ground: bool = True
        self.fall_start_y: float = 100.0
        self.health: float = 20.0
        self.food: int = 20
        self.saturation: float = 5.0
        self.exhaustion: float = 0.0        # FoodData.exhaustionLevel (world/food.py)
        self.food_tick_timer: int = 0
        self.experience_total: int = 0
        self.experience_level: int = 0
        self.experience_progress: float = 0.0
        self.gamemode: str = "creative"
        self.air_supply: int = 300
        self.fire_ticks: int = 0
        self.freeze_ticks: int = 0
        self.damage_cooldown_ticks: int = 0
        self.spawn_protection_ticks: int = 0
        self.last_hurt_amount: float = 0.0
        self.last_damage_reason: str = ""
        self.selected_hotbar_slot: int = 0
        self.personal_spawn: tuple[int, int, int] | None = None
        self.loaded_chunks: set[tuple[int, int]] = set()
        self.tracked_entities: set[int] = set()
        self.tracked_players: set[int] = set()  # 已生成玩家实体的 entity_id
        self.chunk_center: tuple[int, int] = (0, 0)
        self.chunk_stream_task: asyncio.Task | None = None

        # 物品栏状态
        self.inventory_obj = None  # PlayerInventory 实例 (延迟初始化)
        self.inventory_state_id: int = 0  # 物品栏状态序列号

        # 移动速率限制
        self._last_movement_time: float = 0.0
        self._movement_count: int = 0

        # 连接状态
        self.alive = True
        self.keepalive_id: int = 0
        self.keepalive_pending: bool = False
        self.keepalive_sent_at: float = 0.0
        self.keepalive_rtt_ms: float | None = None
        self.teleport_id: int = 0
        self.disconnect_reason: str = ""
        self._cipher = None                 # StreamCipher (online-mode)
        self.verify_token: bytes = b""
        self.profile_properties: list[dict] = []   # 皮肤等 (online-mode)
        self.joined: bool = False           # 已完成进服流程 (已广播加入消息)

        # 客户端设置 (Client Information)
        self.locale: str = "en_us"
        self.client_view_distance: int = 0
        self.skin_parts: int = 0x7F
        self.main_hand: int = 1
        self.client_brand: str = ""
        self.allow_server_listing: bool = True

        # 实体姿态标志 (潜行/疾跑), 用于同步给其他玩家
        self.sneaking: bool = False
        self.sprinting: bool = False
        self.flying: bool = False
        self.last_active: float = 0.0

        logger.debug(f"新连接来自 {self.address}")

    async def send_packet(self, packet_id: int, payload: bytes = b''):
        """发送数据包给客户端。"""
        if not self.alive:
            return
        try:
            frame = pack_packet(packet_id, payload, self.compression_threshold)
            if self._cipher is not None:
                frame = self._cipher.encrypt(frame)
            self.writer.write(frame)
            await self.writer.drain()
        except (ConnectionError, OSError) as e:
            logger.debug(f"发送数据包失败 [{self.address}]: {e}")
            self.alive = False

    def enable_encryption(self, shared_secret: bytes):
        """启用 AES/CFB8 加密 (此后收发的所有字节都加密)。"""
        from network.encryption import DecryptingReader, StreamCipher
        self._cipher = StreamCipher(shared_secret)
        self.reader = DecryptingReader(self.reader, self._cipher)

    async def read_packet(self) -> tuple[int, bytes]:
        """读取一个数据包。返回 (数据包ID, 负载)。"""
        return await read_packet_async(self.reader, self.compression_threshold)

    async def disconnect(self, reason="", log: bool = True):
        """
        断开连接。

        登录/配置/游戏阶段会先发送对应状态的 Disconnect 数据包，
        客户端才能显示断开原因 (而不是 "Connection lost")。
        ``reason`` 可以是字符串或文本组件 dict。
        """
        if not self.alive:
            return
        from protocol.text import plain_text
        reason_text = plain_text(reason) if reason else ""
        if reason:
            try:
                await self._send_disconnect_packet(reason)
            except Exception as e:  # pragma: no cover - best effort
                logger.debug(f"发送 Disconnect 数据包失败 [{self.address}]: {e}")
        self.alive = False
        self.disconnect_reason = reason_text
        if log and self.state in (ConnectionState.LOGIN, ConnectionState.CONFIGURATION,
                                  ConnectionState.PLAY):
            who = self.username or self.address
            logger.info(f"Disconnecting {who} ({self.address}): {reason_text}")
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass

    async def _send_disconnect_packet(self, reason):
        """按当前协议状态发送 Disconnect 数据包。"""
        from protocol.text import component_to_json, encode_component
        from protocol.data_types import write_string
        if self.state == ConnectionState.LOGIN:
            # Login Disconnect 始终是 JSON 文本组件
            await self.send_packet(0x00, write_string(component_to_json(reason)))
        elif self.state == ConnectionState.CONFIGURATION:
            pid = 0x02 if self.protocol_version >= 766 else 0x01
            await self.send_packet(pid, encode_component(reason, self.protocol_version))
        elif self.state == ConnectionState.PLAY:
            from protocol.packet_map import get_clientbound_packet
            pid = get_clientbound_packet(self.protocol_version, "disconnect")
            if pid is not None:
                await self.send_packet(pid, encode_component(reason, self.protocol_version))

    def generate_offline_uuid(self) -> uuid.UUID:
        """根据用户名生成离线模式 UUID。"""
        # 与 Java 版一致: UUID.nameUUIDFromBytes("OfflinePlayer:" + name)
        digest = bytearray(
            hashlib.md5(f"OfflinePlayer:{self.username}".encode("utf-8")).digest()
        )
        digest[6] = (digest[6] & 0x0F) | 0x30
        digest[8] = (digest[8] & 0x3F) | 0x80
        return uuid.UUID(bytes=bytes(digest))

    def __repr__(self):
        return f"<Connection {self.address} state={self.state.name} user={self.username or '未登录'}>"
