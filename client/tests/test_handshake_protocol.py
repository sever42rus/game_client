import asyncio
import string
from uuid import uuid4

from bot.chaos_bots import (
    BOT_NAME_MAX_LENGTH,
    BOT_NAME_MIN_LENGTH,
    random_name,
)
from shared.protocol import (
    OPCODE_PLAYER_SPAWN,
    OPCODE_PLAYER_SPAWNED,
    OPCODE_SET_NAME,
    PlayerSpawnPacket,
    PlayerSpawnedPacket,
    build_set_name_packet,
    read_server_packet,
    validate_player_name,
)


class FakeStreamReader:
    """Имитирует asyncio reader для поэтапного чтения бинарных пакетов."""

    def __init__(self, payload: bytes) -> None:
        """Сохраняет буфер, который будет выдаваться по частям."""
        self._payload = payload
        self._offset = 0

    async def readexactly(self, size: int) -> bytes:
        """Возвращает следующий фрагмент буфера фиксированного размера."""
        chunk = self._payload[self._offset : self._offset + size]

        if len(chunk) != size:
            raise asyncio.IncompleteReadError(partial=chunk, expected=size)

        self._offset += size
        return chunk


def test_validate_player_name_rejects_blank_name() -> None:
    """Проверяет отклонение имени, состоящего только из пробелов."""
    try:
        validate_player_name("   ")
    except ValueError as error:
        assert "whitespace" in str(error)
        return

    raise AssertionError("Ожидалась ошибка валидации имени")


def test_build_set_name_packet_encodes_opcode_length_and_name() -> None:
    """Проверяет сборку пакета SET_NAME с длиной и UTF-8 именем."""
    packet = build_set_name_packet("alice")

    assert packet[:2] == OPCODE_SET_NAME.to_bytes(2, "little")
    assert packet[2] == 5
    assert packet[3:] == b"alice"


def test_read_server_packet_parses_player_spawn_with_name() -> None:
    """Проверяет разбор PLAYER_SPAWN с именем игрока внутри пакета."""
    player_id = uuid4()
    name = "alice"
    payload = bytearray()
    payload.extend(OPCODE_PLAYER_SPAWN.to_bytes(2, "little"))
    payload.extend(player_id.bytes)
    payload.extend((100).to_bytes(4, "little", signed=True))
    payload.extend((200).to_bytes(4, "little", signed=True))
    payload.extend((300).to_bytes(4, "little", signed=True))
    payload.append(1)
    payload.append(len(name))
    payload.extend(name.encode("utf-8"))
    payload.append(0)

    packet = asyncio.run(read_server_packet(FakeStreamReader(bytes(payload))))

    assert isinstance(packet, PlayerSpawnPacket)
    assert packet.player_id == player_id
    assert packet.name == name
    assert packet.x == 100
    assert packet.y == 200
    assert packet.speed == 300


def test_read_server_packet_parses_player_spawned_with_name() -> None:
    """Проверяет разбор PLAYER_SPAWNED с именем игрока внутри пакета."""
    player_id = uuid4()
    name = "bob"
    payload = bytearray()
    payload.extend(OPCODE_PLAYER_SPAWNED.to_bytes(2, "little"))
    payload.extend(player_id.bytes)
    payload.extend((10).to_bytes(4, "little", signed=True))
    payload.extend((20).to_bytes(4, "little", signed=True))
    payload.extend((30).to_bytes(4, "little", signed=True))
    payload.append(4)
    payload.append(len(name))
    payload.extend(name.encode("utf-8"))

    packet = asyncio.run(read_server_packet(FakeStreamReader(bytes(payload))))

    assert isinstance(packet, PlayerSpawnedPacket)
    assert packet.player_id == player_id
    assert packet.name == name
    assert packet.x == 10
    assert packet.y == 20
    assert packet.speed == 30
    assert packet.state_code == 4


def test_random_name_uses_ascii_letters_and_allowed_length() -> None:
    """Проверяет формат случайно сгенерированного имени бота."""
    name = random_name()

    assert BOT_NAME_MIN_LENGTH <= len(name) <= BOT_NAME_MAX_LENGTH
    assert set(name) <= set(string.ascii_lowercase)
