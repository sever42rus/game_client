import asyncio
import os
import sys
import termios
import tty
from dataclasses import dataclass
from math import hypot
from typing import TextIO
from uuid import UUID

from shared.protocol import (
    OwnPlayerPacket,
    PlayerDisconnectedPacket,
    PlayerMoveStartedPacket,
    PlayerSpawnPacket,
    PlayerSpawnedPacket,
    PlayerTargetChangedPacket,
    PlayerUpdatedPacket,
    SnapshotEndPacket,
    build_move_packet,
    build_state_packet,
    read_server_packet,
    state_name_from_code,
    target_type_name_from_code,
)


SERVER_HOST = "127.0.0.1"
SERVER_PORT = 9000
CLIENT_FPS = 60
POSITION_PRINT_RATE = 0.1
PROMPT = "> "
STATE_STANDING = "standing"
STATE_RUNNING = "running"
STATE_WALKING = "walking"
STATE_SITTING = "sitting"
MOVEMENT_RUN = "run"
MOVEMENT_WALK = "walk"
DEFAULT_MOVEMENT = MOVEMENT_RUN
MOVEMENT_ALIASES = {
    "run": MOVEMENT_RUN,
    "running": MOVEMENT_RUN,
    "бег": MOVEMENT_RUN,
    "бежать": MOVEMENT_RUN,
    "walk": MOVEMENT_WALK,
    "walking": MOVEMENT_WALK,
    "шаг": MOVEMENT_WALK,
    "шагом": MOVEMENT_WALK,
    "идти": MOVEMENT_WALK,
}


@dataclass
class PlayerState:
    """Локальное состояние игрока на стороне консольного клиента."""

    id: UUID
    x: float
    y: float
    speed: float | None = None
    state: str = STATE_STANDING
    target_x: float | None = None
    target_y: float | None = None
    selected_target_type: str | None = None
    selected_target_id: UUID | None = None

    def set_target(self, x: int, y: int, speed: float, state: str) -> None:
        """Задает локальную цель движения игрока."""
        self.target_x = x
        self.target_y = y
        self.speed = speed
        self.state = state

    def sync_position(self, x: int, y: int, state: str) -> None:
        """Синхронизирует локальную позицию игрока с серверной позицией."""
        self.x = x
        self.y = y
        self.state = state
        self.target_x = None
        self.target_y = None

    def tick(self, delta_seconds: float) -> bool:
        """Сдвигает игрока к цели за один клиентский кадр."""
        if self.target_x is None or self.target_y is None:
            return False

        if self.speed is None:
            return False

        distance = hypot(self.target_x - self.x, self.target_y - self.y)
        step = self.speed * delta_seconds

        if distance <= step:
            self.x = self.target_x
            self.y = self.target_y
            self.target_x = None
            self.target_y = None
            return True

        ratio = step / distance
        self.x += (self.target_x - self.x) * ratio
        self.y += (self.target_y - self.y) * ratio
        return True

    def is_moving(self) -> bool:
        """Проверяет, есть ли у игрока активная цель движения."""
        return self.target_x is not None and self.target_y is not None

    def set_selected_target(self, target_type: str, target_id: UUID) -> None:
        """Сохраняет выбранную цель игрока."""
        self.selected_target_type = target_type
        self.selected_target_id = target_id

    def clear_selected_target(self) -> None:
        """Очищает выбранную цель игрока."""
        self.selected_target_type = None
        self.selected_target_id = None

    def display(self) -> str:
        """Возвращает строковое представление игрока с округленными координатами."""
        position = (
            f"id={self.id} "
            f"x={round(self.x)} "
            f"y={round(self.y)} "
            f"state={self.state}"
        )

        if not self.is_moving():
            return position

        return (
            f"{position} -> "
            f"x={round(self.target_x or 0)} "
            f"y={round(self.target_y or 0)} "
            f"speed={self.speed or 'unknown'}"
        )


class ClientState:
    """Локальное состояние мира консольного клиента."""

    def __init__(self) -> None:
        """Создает пустое состояние клиента."""
        self.your_id: UUID | None = None
        self.players: dict[UUID, PlayerState] = {}

    def apply_own_player(self, packet: OwnPlayerPacket) -> None:
        """Сохраняет идентификатор текущего игрока."""
        self.your_id = packet.your_id

    def apply_snapshot_player(self, packet: PlayerSpawnPacket) -> None:
        """Добавляет игрока из начальной синхронизации мира."""
        player = self._get_or_create_player(
            player_id=packet.player_id,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )

        if packet.move_target_x is not None and packet.move_target_y is not None:
            player.set_target(
                x=packet.move_target_x,
                y=packet.move_target_y,
                speed=packet.speed,
                state=state_name_from_code(packet.state_code),
            )
        else:
            player.target_x = None
            player.target_y = None

        if packet.target_type_code is not None and packet.target_id is not None:
            player.set_selected_target(
                target_type_name_from_code(packet.target_type_code),
                packet.target_id,
            )
            return

        player.clear_selected_target()

    def apply_spawned(self, packet: PlayerSpawnedPacket) -> None:
        """Добавляет игрока, появившегося после начального снапшота."""
        self._get_or_create_player(
            player_id=packet.player_id,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )

    def apply_move_started(self, packet: PlayerMoveStartedPacket) -> None:
        """Применяет событие начала движения игрока."""
        player = self._get_or_create_player(
            player_id=packet.player_id,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )
        player.set_target(
            x=packet.target_x,
            y=packet.target_y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )

    def apply_updated(self, packet: PlayerUpdatedPacket) -> None:
        """Применяет точное серверное обновление позиции игрока."""
        player = self._get_or_create_player(
            player_id=packet.player_id,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )
        player.sync_position(
            x=packet.x,
            y=packet.y,
            state=state_name_from_code(packet.state_code),
        )
        player.speed = packet.speed

    def apply_disconnected(self, packet: PlayerDisconnectedPacket) -> None:
        """Удаляет отключенного игрока из локального состояния."""
        self.players.pop(packet.player_id, None)
        self._clear_targets_pointing_to_player(packet.player_id)

        if self.your_id == packet.player_id:
            self.your_id = None

    def tick(self, delta_seconds: float) -> bool:
        """Обновляет локальные позиции игроков и возвращает признак движения."""
        has_movement = False

        for player in self.players.values():
            if player.tick(delta_seconds):
                has_movement = True

        return has_movement

    def display(self) -> str:
        """Возвращает строку с текущим локальным состоянием игроков."""
        if not self.players:
            return "players: none"

        players = " | ".join(player.display() for player in self.players.values())
        return f"players: {players}"

    def own_position_display(self) -> str:
        """Возвращает строку с координатами текущего клиента."""
        if self.your_id is None:
            return "your position: unknown"

        player = self.players.get(self.your_id)

        if player is None:
            return "your position: unknown"

        return (
            f"your position: "
            f"x={round(player.x)} "
            f"y={round(player.y)} "
            f"state={player.state}"
        )

    def _get_or_create_player(
        self,
        player_id: UUID,
        x: int,
        y: int,
        speed: int,
        state: str,
    ) -> PlayerState:
        """Возвращает существующего игрока или создает нового."""
        if player_id not in self.players:
            self.players[player_id] = PlayerState(
                id=player_id,
                x=x,
                y=y,
                speed=speed,
                state=state,
            )
        else:
            self.players[player_id].x = x
            self.players[player_id].y = y
            self.players[player_id].speed = speed
            self.players[player_id].state = state

        return self.players[player_id]

    def _clear_targets_pointing_to_player(self, player_id: UUID) -> None:
        """Очищает ссылки на выбранную цель у всех игроков."""
        for player in self.players.values():
            if player.selected_target_id == player_id:
                player.clear_selected_target()


class ConsoleIO:
    """Управляет консольным выводом без поломки текущего пользовательского ввода."""

    def __init__(self, output: TextIO | None = None, prompt: str = PROMPT) -> None:
        """Создает консольный вывод с буфером текущей строки ввода."""
        self._output = output or sys.stdout
        self._prompt = prompt
        self._input_buffer = ""

    def write_line(self, message: str) -> None:
        """Печатает сообщение отдельной строкой и восстанавливает текущий ввод."""
        self._write(f"\r\033[2K{message}\n")
        self.redraw_prompt()

    def redraw_prompt(self) -> None:
        """Перерисовывает prompt и текущий буфер пользовательского ввода."""
        self._write(f"\r\033[2K{self._prompt}{self._input_buffer}")

    def feed_text(self, text: str) -> list[str]:
        """Обрабатывает введенные символы и возвращает завершенные строки."""
        completed_lines = []

        for char in text:
            if char in {"\n", "\r"}:
                completed_lines.append(self._input_buffer)
                self._input_buffer = ""
                self._write("\n")
                self.redraw_prompt()
                continue

            if char in {"\x7f", "\b"}:
                self._input_buffer = self._input_buffer[:-1]
                self.redraw_prompt()
                continue

            if char == "\x04":
                completed_lines.append("quit")
                continue

            if char == "\x03":
                completed_lines.append("quit")
                continue

            if char.isprintable():
                self._input_buffer += char
                self._write(char)

        return completed_lines

    def _write(self, value: str) -> None:
        """Записывает строку в поток вывода и сразу сбрасывает буфер."""
        self._output.write(value)
        self._output.flush()


def parse_coordinates(raw_value: str) -> tuple[int, int] | None:
    """Разбирает строку консоли в пару целых координат."""
    parts = raw_value.strip().replace(",", " ").split()

    if len(parts) != 2:
        return None

    try:
        return int(round(float(parts[0]))), int(round(float(parts[1])))
    except ValueError:
        return None


def movement_from_alias(raw_value: str) -> str | None:
    """Возвращает режим движения по текстовому псевдониму пользователя."""
    return MOVEMENT_ALIASES.get(raw_value.strip().lower())


def parse_move_input(raw_value: str) -> tuple[int, int, str] | None:
    """Разбирает строку консоли в координаты и режим движения."""
    parts = raw_value.strip().replace(",", " ").split()

    if len(parts) == 2:
        coordinates = parse_coordinates(raw_value)

        if coordinates is None:
            return None

        return coordinates[0], coordinates[1], DEFAULT_MOVEMENT

    if len(parts) != 3:
        return None

    movement = movement_from_alias(parts[0])

    if movement is None:
        return None

    coordinates = parse_coordinates(" ".join(parts[1:]))

    if coordinates is None:
        return None

    return coordinates[0], coordinates[1], movement


def state_command_from_input(raw_value: str) -> str | None:
    """Возвращает серверную команду состояния из пользовательского ввода."""
    command = raw_value.strip().lower()

    if command in {"stand", "встать"}:
        return "stand"

    if command in {"sit", "сесть"}:
        return "sit"

    return None


def handle_server_message(
    state: ClientState,
    packet: object,
    console: ConsoleIO,
) -> None:
    """Применяет бинарный пакет сервера к локальному состоянию клиента."""
    if isinstance(packet, OwnPlayerPacket):
        state.apply_own_player(packet)
        console.write_line(f"own player: your_id={state.your_id}")
        return

    if isinstance(packet, PlayerSpawnPacket):
        state.apply_snapshot_player(packet)
        return

    if isinstance(packet, SnapshotEndPacket):
        console.write_line("snapshot complete")
        console.write_line(state.display())
        return

    if isinstance(packet, PlayerSpawnedPacket):
        state.apply_spawned(packet)
        console.write_line(f"joined: {packet.player_id}")
        return

    if isinstance(packet, PlayerMoveStartedPacket):
        state.apply_move_started(packet)
        console.write_line(f"move started: {packet.player_id}")
        return

    if isinstance(packet, PlayerUpdatedPacket):
        state.apply_updated(packet)
        console.write_line(f"server sync: {packet.player_id}")
        return

    if isinstance(packet, PlayerTargetChangedPacket):
        player = state.players.get(packet.player_id)

        if player is None:
            return

        if packet.target_type_code is None or packet.target_id is None:
            player.clear_selected_target()
            return

        player.set_selected_target(
            target_type_name_from_code(packet.target_type_code),
            packet.target_id,
        )
        return

    if isinstance(packet, PlayerDisconnectedPacket):
        state.apply_disconnected(packet)
        console.write_line(f"disconnected: {packet.player_id}")
        return

    console.write_line(f"server packet: {packet!r}")


async def server_read_loop(
    reader: asyncio.StreamReader,
    state: ClientState,
    console: ConsoleIO,
) -> None:
    """Читает бинарные пакеты сервера и применяет их к локальному состоянию."""
    try:
        while True:
            packet = await read_server_packet(reader)
            handle_server_message(state, packet, console)
    except asyncio.IncompleteReadError:
        console.write_line("server connection closed")
    except ValueError as error:
        console.write_line(f"protocol error: {error}")


async def render_loop(state: ClientState, console: ConsoleIO) -> None:
    """Обновляет локальные координаты игроков с клиентским FPS."""
    frame_delay = 1 / CLIENT_FPS
    print_delay = 1 / POSITION_PRINT_RATE
    last_tick = asyncio.get_running_loop().time()
    last_print = last_tick

    while True:
        await asyncio.sleep(frame_delay)

        now = asyncio.get_running_loop().time()
        delta_seconds = now - last_tick
        last_tick = now

        state.tick(delta_seconds)

        if now - last_print >= print_delay:
            console.write_line(state.own_position_display())
            last_print = now


async def input_loop(
    writer: asyncio.StreamWriter,
    console: ConsoleIO,
) -> None:
    """Читает координаты из консоли и отправляет команды движения серверу."""
    if sys.stdin.isatty():
        await terminal_input_loop(writer, console)
        return

    await fallback_input_loop(writer, console)


async def terminal_input_loop(
    writer: asyncio.StreamWriter,
    console: ConsoleIO,
) -> None:
    """Читает посимвольный TTY-ввод и не дает выводу сбивать prompt."""
    loop = asyncio.get_running_loop()
    input_queue: asyncio.Queue[str] = asyncio.Queue()
    stdin_fd = sys.stdin.fileno()
    terminal_settings = termios.tcgetattr(stdin_fd)

    def on_stdin_ready() -> None:
        """Читает доступные символы stdin и складывает завершенные строки в очередь."""
        data = os.read(stdin_fd, 1024).decode(errors="ignore")

        for line in console.feed_text(data):
            input_queue.put_nowait(line)

    console.write_line("enter coordinates as: x y")
    console.write_line("example: 100 200")
    console.write_line("movement examples: walk 100 200, run 100 200")
    console.write_line("state commands: stand/sit or встать/сесть")
    console.write_line("type 'q' or 'quit' to exit")
    console.redraw_prompt()

    tty.setcbreak(stdin_fd)
    loop.add_reader(stdin_fd, on_stdin_ready)

    try:
        while True:
            raw_value = await input_queue.get()

            if await handle_input_line(raw_value, writer, console):
                return
    finally:
        loop.remove_reader(stdin_fd)
        termios.tcsetattr(stdin_fd, termios.TCSADRAIN, terminal_settings)


async def fallback_input_loop(
    writer: asyncio.StreamWriter,
    console: ConsoleIO,
) -> None:
    """Читает строки через input для окружений без интерактивного TTY."""
    loop = asyncio.get_running_loop()

    console.write_line("enter coordinates as: x y")
    console.write_line("example: 100 200")
    console.write_line("movement examples: walk 100 200, run 100 200")
    console.write_line("state commands: stand/sit or встать/сесть")
    console.write_line("type 'q' or 'quit' to exit")

    while True:
        raw_value = await loop.run_in_executor(None, input, PROMPT)

        if await handle_input_line(raw_value, writer, console):
            return


async def handle_input_line(
    raw_value: str,
    writer: asyncio.StreamWriter,
    console: ConsoleIO,
) -> bool:
    """Обрабатывает завершенную строку ввода и возвращает признак выхода."""
    command = raw_value.strip().lower()

    if command in {"q", "quit", "exit"}:
        writer.close()
        await writer.wait_closed()
        return True

    state_command = state_command_from_input(raw_value)

    if state_command is not None:
        writer.write(build_state_packet(state_command))
        await writer.drain()
        return False

    move_command = parse_move_input(raw_value)

    if move_command is None:
        console.write_line("invalid input, expected: x y or walk/run x y")
        return False

    packet = build_move_packet(*move_command)
    writer.write(packet)
    await writer.drain()
    return False


async def main() -> None:
    """Запускает консольный TCP-клиент."""
    state = ClientState()
    console = ConsoleIO()
    reader, writer = await asyncio.open_connection(
        SERVER_HOST,
        SERVER_PORT,
    )
    console.write_line(f"client connected, server: {SERVER_HOST}:{SERVER_PORT}")

    render_task = asyncio.create_task(render_loop(state, console))
    reader_task = asyncio.create_task(server_read_loop(reader, state, console))
    input_task = asyncio.create_task(input_loop(writer, console))

    try:
        done, pending = await asyncio.wait(
            {input_task, reader_task},
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in done:
            task.result()

        for task in pending:
            task.cancel()
    finally:
        render_task.cancel()
        reader_task.cancel()
        input_task.cancel()
        await asyncio.gather(
            render_task,
            reader_task,
            input_task,
            return_exceptions=True,
        )
        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
