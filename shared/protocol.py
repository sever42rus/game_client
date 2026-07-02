import struct
from dataclasses import dataclass
from uuid import UUID


OPCODE_SET_NAME = 0x0100
OPCODE_MOVE = 0x0101
OPCODE_STAND = 0x0102
OPCODE_SIT = 0x0103
OPCODE_SELECT_TARGET = 0x0104
OPCODE_CLEAR_TARGET = 0x0105

OPCODE_OWN_PLAYER = 0x0201
OPCODE_PLAYER_SPAWN = 0x0202
OPCODE_SNAPSHOT_END = 0x0203
OPCODE_PLAYER_SPAWNED = 0x0204
OPCODE_PLAYER_MOVE_STARTED = 0x0205
OPCODE_PLAYER_UPDATED = 0x0206
OPCODE_PLAYER_TARGET_CHANGED = 0x0207
OPCODE_PLAYER_DISCONNECTED = 0x0208

MOVEMENT_WALK = 1
MOVEMENT_RUN = 2

TARGET_TYPE_PLAYER = 1

STATE_STANDING = 1
STATE_WALKING = 2
STATE_RUNNING = 3
STATE_SITTING = 4

PLAYER_SPAWN_HAS_TARGET = 1
PLAYER_SPAWN_HAS_MOVE_TARGET = 2
PLAYER_TARGET_CHANGED_HAS_TARGET = 1

MOVEMENT_CODE_BY_NAME = {
    "walk": MOVEMENT_WALK,
    "run": MOVEMENT_RUN,
}
TARGET_TYPE_CODE_BY_NAME = {
    "player": TARGET_TYPE_PLAYER,
}
STATE_OPCODE_BY_COMMAND = {
    "stand": OPCODE_STAND,
    "sit": OPCODE_SIT,
}
STATE_NAME_BY_CODE = {
    STATE_STANDING: "standing",
    STATE_WALKING: "walking",
    STATE_RUNNING: "running",
    STATE_SITTING: "sitting",
}
TARGET_TYPE_NAME_BY_CODE = {
    TARGET_TYPE_PLAYER: "player",
}
MAX_PLAYER_NAME_BYTES = 24


class PacketReader:
    """Читает примитивы бинарного протокола из буфера."""

    def __init__(self, payload: bytes) -> None:
        """Создает reader поверх бинарного payload."""
        self._payload = payload
        self._offset = 0

    def read_c(self) -> int:
        """Читает беззнаковый байт."""
        return self._read_struct("<B")

    def read_h(self) -> int:
        """Читает беззнаковое короткое число в little-endian."""
        return self._read_struct("<H")

    def read_d(self) -> int:
        """Читает знаковое int32 в little-endian."""
        return self._read_struct("<i")

    def read_bool(self) -> bool:
        """Читает логическое значение из одного байта."""
        return bool(self.read_c())

    def read_uuid(self) -> UUID:
        """Читает UUID из 16 сырых байт."""
        return UUID(bytes=self._read_bytes(16))

    def read_utf8(self, size: int) -> str:
        """Читает UTF-8 строку фиксированной длины в байтах."""
        return self._read_bytes(size).decode("utf-8")

    def ensure_finished(self) -> None:
        """Проверяет, что буфер прочитан полностью."""
        if self._offset != len(self._payload):
            raise ValueError("packet payload has unread bytes")

    def _read_struct(self, pattern: str) -> int:
        """Читает число по struct-паттерну и сдвигает offset."""
        size = struct.calcsize(pattern)
        value = struct.unpack_from(pattern, self._payload, self._offset)[0]
        self._offset += size
        return value

    def _read_bytes(self, size: int) -> bytes:
        """Читает фиксированное число байт из буфера."""
        chunk = self._payload[self._offset : self._offset + size]

        if len(chunk) != size:
            raise ValueError("packet payload is truncated")

        self._offset += size
        return chunk


class PacketWriter:
    """Собирает бинарные пакеты клиентских команд."""

    def __init__(self) -> None:
        """Создает пустой writer."""
        self._chunks: list[bytes] = []

    def write_c(self, value: int) -> None:
        """Записывает беззнаковый байт."""
        self._chunks.append(struct.pack("<B", value))

    def write_h(self, value: int) -> None:
        """Записывает беззнаковое короткое число в little-endian."""
        self._chunks.append(struct.pack("<H", value))

    def write_d(self, value: int) -> None:
        """Записывает знаковое int32 в little-endian."""
        self._chunks.append(struct.pack("<i", value))

    def write_bool(self, value: bool) -> None:
        """Записывает логическое значение в один байт."""
        self.write_c(1 if value else 0)

    def write_uuid(self, value: UUID) -> None:
        """Записывает UUID как 16 сырых байт."""
        self._chunks.append(value.bytes)

    def write_utf8(self, value: str) -> None:
        """Записывает UTF-8 строку без префикса длины."""
        self._chunks.append(value.encode("utf-8"))

    def to_bytes(self) -> bytes:
        """Возвращает собранный бинарный пакет."""
        return b"".join(self._chunks)


@dataclass(frozen=True)
class OwnPlayerPacket:
    """Содержит идентификатор текущего игрока."""

    your_id: UUID


@dataclass(frozen=True)
class PlayerSpawnPacket:
    """Содержит данные появления игрока в снапшоте."""

    player_id: UUID
    name: str
    x: int
    y: int
    speed: int
    state_code: int
    target_type_code: int | None
    target_id: UUID | None
    move_target_x: int | None
    move_target_y: int | None


@dataclass(frozen=True)
class PlayerSpawnedPacket:
    """Содержит данные появления игрока после снапшота."""

    player_id: UUID
    name: str
    x: int
    y: int
    speed: int
    state_code: int


@dataclass(frozen=True)
class PlayerMoveStartedPacket:
    """Содержит данные начала движения игрока."""

    player_id: UUID
    x: int
    y: int
    speed: int
    state_code: int
    target_x: int
    target_y: int


@dataclass(frozen=True)
class PlayerUpdatedPacket:
    """Содержит точное обновление состояния игрока."""

    player_id: UUID
    x: int
    y: int
    speed: int
    state_code: int


@dataclass(frozen=True)
class PlayerTargetChangedPacket:
    """Содержит изменение выбранной цели игрока."""

    player_id: UUID
    target_type_code: int | None
    target_id: UUID | None


@dataclass(frozen=True)
class PlayerDisconnectedPacket:
    """Содержит идентификатор отключившегося игрока."""

    player_id: UUID


@dataclass(frozen=True)
class SnapshotEndPacket:
    """Помечает завершение начальной загрузки мира."""


ServerPacket = (
    OwnPlayerPacket
    | PlayerSpawnPacket
    | SnapshotEndPacket
    | PlayerSpawnedPacket
    | PlayerMoveStartedPacket
    | PlayerUpdatedPacket
    | PlayerTargetChangedPacket
    | PlayerDisconnectedPacket
)


def movement_code_from_name(movement: str) -> int:
    """Возвращает числовой код режима движения."""
    movement_code = MOVEMENT_CODE_BY_NAME.get(movement)

    if movement_code is None:
        raise ValueError(f"unsupported movement: {movement}")

    return movement_code


def state_opcode_from_command(command: str) -> int:
    """Возвращает opcode команды состояния."""
    opcode = STATE_OPCODE_BY_COMMAND.get(command)

    if opcode is None:
        raise ValueError(f"unsupported state command: {command}")

    return opcode


def target_type_code_from_name(target_type: str) -> int:
    """Возвращает числовой код типа цели."""
    target_type_code = TARGET_TYPE_CODE_BY_NAME.get(target_type)

    if target_type_code is None:
        raise ValueError(f"unsupported target type: {target_type}")

    return target_type_code


def state_name_from_code(state_code: int) -> str:
    """Преобразует числовой код состояния в строковое имя."""
    state_name = STATE_NAME_BY_CODE.get(state_code)

    if state_name is None:
        raise ValueError(f"unsupported state code: {state_code}")

    return state_name


def target_type_name_from_code(target_type_code: int) -> str:
    """Преобразует числовой код типа цели в строковое имя."""
    target_type_name = TARGET_TYPE_NAME_BY_CODE.get(target_type_code)

    if target_type_name is None:
        raise ValueError(f"unsupported target type code: {target_type_code}")

    return target_type_name


def validate_player_name(name: str) -> None:
    """Проверяет имя игрока по правилам клиентского handshake."""
    if not name:
        raise ValueError("player name must not be empty")

    if not name.strip():
        raise ValueError("player name must not contain only whitespace")

    name_bytes = name.encode("utf-8")

    if len(name_bytes) > MAX_PLAYER_NAME_BYTES:
        raise ValueError(
            f"player name must be at most {MAX_PLAYER_NAME_BYTES} bytes in utf-8"
        )


def build_set_name_packet(name: str) -> bytes:
    """Собирает бинарный пакет передачи имени игрока."""
    validate_player_name(name)
    encoded_name = name.encode("utf-8")
    writer = PacketWriter()
    writer.write_h(OPCODE_SET_NAME)
    writer.write_c(len(encoded_name))
    writer.write_utf8(name)
    return writer.to_bytes()


def build_move_packet(x: int, y: int, movement: str) -> bytes:
    """Собирает бинарный пакет команды движения."""
    writer = PacketWriter()
    writer.write_h(OPCODE_MOVE)
    writer.write_d(x)
    writer.write_d(y)
    writer.write_c(movement_code_from_name(movement))
    return writer.to_bytes()


def build_state_packet(command: str) -> bytes:
    """Собирает бинарный пакет команды смены состояния."""
    writer = PacketWriter()
    writer.write_h(state_opcode_from_command(command))
    return writer.to_bytes()


def build_select_target_packet(target_type: str, target_id: UUID) -> bytes:
    """Собирает бинарный пакет выбора цели."""
    writer = PacketWriter()
    writer.write_h(OPCODE_SELECT_TARGET)
    writer.write_c(target_type_code_from_name(target_type))
    writer.write_uuid(target_id)
    return writer.to_bytes()


def build_clear_target_packet() -> bytes:
    """Собирает бинарный пакет сброса цели."""
    writer = PacketWriter()
    writer.write_h(OPCODE_CLEAR_TARGET)
    return writer.to_bytes()


async def read_server_packet(reader) -> ServerPacket:
    """Читает один бинарный пакет сервера из TCP-потока."""
    opcode = struct.unpack("<H", await reader.readexactly(2))[0]

    if opcode == OPCODE_OWN_PLAYER:
        return OwnPlayerPacket(your_id=UUID(bytes=await reader.readexactly(16)))

    if opcode == OPCODE_PLAYER_SPAWN:
        return await _read_player_spawn_packet(reader)

    if opcode == OPCODE_SNAPSHOT_END:
        return SnapshotEndPacket()

    if opcode == OPCODE_PLAYER_SPAWNED:
        return await _read_player_spawned_packet(reader)

    if opcode == OPCODE_PLAYER_MOVE_STARTED:
        return _read_player_move_started_packet(await reader.readexactly(37))

    if opcode == OPCODE_PLAYER_UPDATED:
        return _read_player_updated_packet(await reader.readexactly(29))

    if opcode == OPCODE_PLAYER_TARGET_CHANGED:
        return await _read_player_target_changed_packet(reader)

    if opcode == OPCODE_PLAYER_DISCONNECTED:
        return PlayerDisconnectedPacket(
            player_id=UUID(bytes=await reader.readexactly(16)),
        )

    raise ValueError(f"unknown server opcode: 0x{opcode:04x}")


async def _read_player_spawn_packet(reader) -> PlayerSpawnPacket:
    """Разбирает пакет появления игрока в снапшоте."""
    payload = bytearray(await reader.readexactly(29))
    name_length = struct.unpack("<B", await reader.readexactly(1))[0]
    payload.append(name_length)
    payload.extend(await reader.readexactly(name_length))
    payload.extend(await reader.readexactly(1))
    packet = PacketReader(bytes(payload))
    player_id = packet.read_uuid()
    x = packet.read_d()
    y = packet.read_d()
    speed = packet.read_d()
    state_code = packet.read_c()
    name_length = packet.read_c()
    name = packet.read_utf8(name_length)
    flags = packet.read_c()
    target_type_code = None
    target_id = None
    move_target_x = None
    move_target_y = None

    if flags & PLAYER_SPAWN_HAS_TARGET:
        extra_payload = await reader.readexactly(17)
        extra_packet = PacketReader(extra_payload)
        target_type_code = extra_packet.read_c()
        target_id = extra_packet.read_uuid()
        extra_packet.ensure_finished()

    if flags & PLAYER_SPAWN_HAS_MOVE_TARGET:
        extra_payload = await reader.readexactly(8)
        extra_packet = PacketReader(extra_payload)
        move_target_x = extra_packet.read_d()
        move_target_y = extra_packet.read_d()
        extra_packet.ensure_finished()

    packet.ensure_finished()
    return PlayerSpawnPacket(
        player_id=player_id,
        name=name,
        x=x,
        y=y,
        speed=speed,
        state_code=state_code,
        target_type_code=target_type_code,
        target_id=target_id,
        move_target_x=move_target_x,
        move_target_y=move_target_y,
    )


async def _read_player_spawned_packet(reader) -> PlayerSpawnedPacket:
    """Разбирает пакет появления игрока после снапшота."""
    payload = bytearray(await reader.readexactly(29))
    name_length = struct.unpack("<B", await reader.readexactly(1))[0]
    payload.append(name_length)
    payload.extend(await reader.readexactly(name_length))
    packet = PacketReader(bytes(payload))
    player_id = packet.read_uuid()
    x = packet.read_d()
    y = packet.read_d()
    speed = packet.read_d()
    state_code = packet.read_c()
    name = packet.read_utf8(packet.read_c())
    packet.ensure_finished()
    return PlayerSpawnedPacket(
        player_id=player_id,
        name=name,
        x=x,
        y=y,
        speed=speed,
        state_code=state_code,
    )


def _read_player_move_started_packet(payload: bytes) -> PlayerMoveStartedPacket:
    """Разбирает пакет начала движения игрока."""
    packet = PacketReader(payload)
    move_started = PlayerMoveStartedPacket(
        player_id=packet.read_uuid(),
        x=packet.read_d(),
        y=packet.read_d(),
        speed=packet.read_d(),
        state_code=packet.read_c(),
        target_x=packet.read_d(),
        target_y=packet.read_d(),
    )
    packet.ensure_finished()
    return move_started


def _read_player_updated_packet(payload: bytes) -> PlayerUpdatedPacket:
    """Разбирает пакет точного обновления игрока."""
    packet = PacketReader(payload)
    updated = PlayerUpdatedPacket(
        player_id=packet.read_uuid(),
        x=packet.read_d(),
        y=packet.read_d(),
        speed=packet.read_d(),
        state_code=packet.read_c(),
    )
    packet.ensure_finished()
    return updated


async def _read_player_target_changed_packet(reader) -> PlayerTargetChangedPacket:
    """Разбирает пакет изменения выбранной цели игрока."""
    payload = await reader.readexactly(17)
    packet = PacketReader(payload)
    player_id = packet.read_uuid()
    flags = packet.read_c()

    if flags & PLAYER_TARGET_CHANGED_HAS_TARGET:
        extra_payload = await reader.readexactly(17)
        extra_packet = PacketReader(extra_payload)
        target_type_code = extra_packet.read_c()
        target_id = extra_packet.read_uuid()
        extra_packet.ensure_finished()
        packet.ensure_finished()
        return PlayerTargetChangedPacket(
            player_id=player_id,
            target_type_code=target_type_code,
            target_id=target_id,
        )

    packet.ensure_finished()
    return PlayerTargetChangedPacket(
        player_id=player_id,
        target_type_code=None,
        target_id=None,
    )
