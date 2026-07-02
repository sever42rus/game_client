import argparse
import asyncio
import ipaddress
from dataclasses import dataclass
from datetime import datetime
from math import hypot
from math import dist
from uuid import UUID

import pygame

from shared.protocol import (
    OwnPlayerPacket,
    PlayerDisconnectedPacket,
    PlayerMoveStartedPacket,
    PlayerSpawnPacket,
    PlayerSpawnedPacket,
    PlayerTargetChangedPacket,
    PlayerUpdatedPacket,
    SnapshotEndPacket,
    build_clear_target_packet,
    build_move_packet,
    build_set_name_packet,
    build_select_target_packet,
    build_state_packet,
    read_server_packet,
    state_name_from_code,
    target_type_name_from_code,
    validate_player_name,
)


CLIENT_FPS = 60
GAME_AREA_WIDTH = 800
WINDOW_HEIGHT = 600
DEBUG_PANEL_WIDTH = 280
WINDOW_WIDTH = GAME_AREA_WIDTH + DEBUG_PANEL_WIDTH * 2
PLAYER_SIZE = 24
BACKGROUND_COLOR = (28, 31, 36)
GRID_COLOR = (45, 49, 56)
OWN_PLAYER_COLOR = (70, 155, 255)
OTHER_PLAYER_COLOR = (230, 180, 80)
WALKING_PLAYER_COLOR = (95, 205, 145)
SITTING_PLAYER_COLOR = (165, 120, 220)
TARGET_COLOR = (235, 235, 235)
TARGET_LINK_DASH_LENGTH = 8
TARGET_LINK_GAP_LENGTH = 6
TEXT_COLOR = (230, 235, 240)
CURSOR_COLOR = (245, 245, 245)
DEBUG_PANEL_COLOR = (18, 20, 24)
DEBUG_TEXT_COLOR = (205, 215, 225)
DEBUG_MAX_MESSAGES = 8
DEBUG_FONT_SIZE = 16
DEBUG_PANEL_PADDING = 8
DEBUG_PANEL_HEADER_GAP = 8
DEBUG_PANEL_LINE_GAP = 2
CURSOR_CROSSHAIR_SIZE = 10
CURSOR_CROSSHAIR_GAP = 3
CAMERA_EDGE_MARGIN = 40
CAMERA_SCROLL_SPEED = 300
GRID_STEP = 50
STATE_STANDING = "standing"
STATE_RUNNING = "running"
STATE_WALKING = "walking"
STATE_SITTING = "sitting"
MOVEMENT_RUN = "run"
MOVEMENT_WALK = "walk"
DEFAULT_MOVEMENT = MOVEMENT_RUN
STATUS_ENTER_NAME = "enter_name"
STATUS_CONNECTING = "connecting"
STATUS_WAITING_FOR_WORLD = "waiting_for_world"
STATUS_CONNECTED = "connected"
MAX_NAME_BYTES = 24
NAME_INPUT_WIDTH = 360
NAME_INPUT_HEIGHT = 44
NAME_INPUT_BACKGROUND = (16, 18, 22)
NAME_INPUT_BORDER = (90, 110, 130)
NAME_INPUT_BORDER_ACTIVE = (150, 190, 235)
NAME_SCREEN_HINT_COLOR = (190, 198, 208)
NAME_SCREEN_ERROR_COLOR = (230, 110, 110)
NAME_SCREEN_TITLE = "Вход в мир"
NAME_SCREEN_HINT = "Введите имя игрока и нажмите Enter"
NAME_PLACEHOLDER = "Имя игрока"
CLIPBOARD_MIME_TEXT = "text/plain;charset=utf-8"


@dataclass
class PlayerState:
    """Локальное состояние игрока на стороне pygame-клиента."""

    id: UUID
    name: str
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


@dataclass
class CameraState:
    """Хранит смещение камеры относительно мировых координат."""

    offset_x: float = 0
    offset_y: float = 0
    is_centered_on_spawn: bool = False

    def world_to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Преобразует мировые координаты в экранные."""
        return round(x - self.offset_x), round(y - self.offset_y)

    def screen_to_world(self, x: int, y: int) -> tuple[int, int]:
        """Преобразует экранные координаты в мировые."""
        return round(x + self.offset_x), round(y + self.offset_y)

    def center_on_player(
        self,
        player: PlayerState | None,
        game_area_width: int,
    ) -> None:
        """Центрирует камеру на текущем игроке."""
        if player is None:
            return

        self.offset_x = player.x - game_area_width / 2
        self.offset_y = player.y - WINDOW_HEIGHT / 2

    def center_on_player_once(
        self,
        player: PlayerState | None,
        game_area_width: int,
    ) -> None:
        """Один раз центрирует камеру на текущем игроке."""
        if self.is_centered_on_spawn or player is None:
            return

        self.center_on_player(player, game_area_width)
        self.is_centered_on_spawn = True

    def tick(self, delta_seconds: float, game_area_rect: pygame.Rect) -> None:
        """Сдвигает камеру при толкании курсором краев окна."""
        mouse_x, mouse_y = pygame.mouse.get_pos()
        direction_x = 0
        direction_y = 0

        if game_area_rect.left <= mouse_x <= game_area_rect.left + CAMERA_EDGE_MARGIN:
            direction_x = -1
        elif (
            game_area_rect.right - CAMERA_EDGE_MARGIN
            <= mouse_x
            <= game_area_rect.right
        ):
            direction_x = 1

        if mouse_y <= CAMERA_EDGE_MARGIN:
            direction_y = -1
        elif mouse_y >= WINDOW_HEIGHT - CAMERA_EDGE_MARGIN:
            direction_y = 1

        self.offset_x += direction_x * CAMERA_SCROLL_SPEED * delta_seconds
        self.offset_y += direction_y * CAMERA_SCROLL_SPEED * delta_seconds


@dataclass(frozen=True)
class ClientConfig:
    """Хранит настройки подключения pygame-клиента к серверу."""

    host: str
    port: int


class ClientState:
    """Локальное состояние мира pygame-клиента."""

    def __init__(self) -> None:
        """Создает пустое состояние клиента."""
        self.your_id: UUID | None = None
        self.players: dict[UUID, PlayerState] = {}
        self.status = STATUS_ENTER_NAME
        self.player_name = ""
        self.debug_enabled = True
        self.incoming_debug_messages: list[str] = []
        self.outgoing_debug_messages: list[str] = []

    def set_player_name(self, name: str) -> None:
        """Сохраняет имя текущего клиента для handshake и локальной модели."""
        self.player_name = name

    def apply_own_player(self, packet: OwnPlayerPacket) -> None:
        """Сохраняет идентификатор текущего игрока."""
        self.your_id = packet.your_id

    def apply_snapshot_player(self, packet: PlayerSpawnPacket) -> None:
        """Добавляет игрока из начального снапшота в локальный мир."""
        player = self._get_or_create_player(
            player_id=packet.player_id,
            name=packet.name,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )

        if packet.target_type_code is not None and packet.target_id is not None:
            player.set_selected_target(
                target_type_name_from_code(packet.target_type_code),
                packet.target_id,
            )
        else:
            player.clear_selected_target()

        if packet.move_target_x is not None and packet.move_target_y is not None:
            player.set_target(
                x=packet.move_target_x,
                y=packet.move_target_y,
                speed=packet.speed,
                state=state_name_from_code(packet.state_code),
            )
            return

        player.target_x = None
        player.target_y = None

    def apply_snapshot_end(self) -> None:
        """Отмечает завершение начальной синхронизации мира."""
        self.status = STATUS_CONNECTED

    def apply_spawned(self, packet: PlayerSpawnedPacket) -> None:
        """Добавляет игрока, появившегося после завершения снапшота."""
        self._get_or_create_player(
            player_id=packet.player_id,
            name=packet.name,
            x=packet.x,
            y=packet.y,
            speed=packet.speed,
            state=state_name_from_code(packet.state_code),
        )

    def apply_move_started(self, packet: PlayerMoveStartedPacket) -> None:
        """Применяет событие начала движения игрока."""
        player = self._get_or_create_player(
            player_id=packet.player_id,
            name=self._player_name(packet.player_id),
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
            name=self._player_name(packet.player_id),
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

    def apply_target_changed(self, packet: PlayerTargetChangedPacket) -> None:
        """Применяет изменение выбранной цели игрока."""
        player = self.players.get(packet.player_id)

        if player is None:
            return

        if packet.target_type_code is None or packet.target_id is None:
            player.clear_selected_target()
            return

        player.set_selected_target(
            target_type_name_from_code(packet.target_type_code),
            packet.target_id,
        )

    def apply_disconnected(self, packet: PlayerDisconnectedPacket) -> None:
        """Удаляет отключенного игрока из локального состояния."""
        self.players.pop(packet.player_id, None)
        self._clear_targets_pointing_to_player(packet.player_id)

        if self.your_id == packet.player_id:
            self.your_id = None

    def add_incoming_debug_message(self, message: str) -> None:
        """Добавляет входящее сообщение в ограниченный debug-журнал."""
        self.incoming_debug_messages.append(message)
        self.incoming_debug_messages = self.incoming_debug_messages[-DEBUG_MAX_MESSAGES:]

    def add_outgoing_debug_message(self, message: str) -> None:
        """Добавляет исходящее сообщение в ограниченный debug-журнал."""
        self.outgoing_debug_messages.append(message)
        self.outgoing_debug_messages = self.outgoing_debug_messages[-DEBUG_MAX_MESSAGES:]

    def copy_incoming_debug_messages(self) -> str:
        """Возвращает входящие debug-сообщения одной строкой для буфера обмена."""
        if not self.incoming_debug_messages:
            return "no messages"

        return "\n".join(self.incoming_debug_messages)

    def toggle_debug(self) -> None:
        """Переключает видимость debug-панели."""
        self.debug_enabled = not self.debug_enabled

    def tick(self, delta_seconds: float) -> None:
        """Обновляет локальные позиции игроков."""
        for player in self.players.values():
            player.tick(delta_seconds)

    def own_player(self) -> PlayerState | None:
        """Возвращает локальное состояние текущего игрока."""
        if self.your_id is None:
            return None

        return self.players.get(self.your_id)

    def _get_or_create_player(
        self,
        player_id: UUID,
        name: str,
        x: int,
        y: int,
        speed: int,
        state: str,
    ) -> PlayerState:
        """Возвращает существующего игрока или создает нового."""
        if player_id not in self.players:
            self.players[player_id] = PlayerState(
                id=player_id,
                name=name,
                x=x,
                y=y,
                speed=speed,
                state=state,
            )
        else:
            self.players[player_id].name = name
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

    def _player_name(self, player_id: UUID) -> str:
        """Возвращает известное имя игрока или запасной идентификатор."""
        player = self.players.get(player_id)

        if player is not None:
            return player.name

        if self.your_id == player_id and self.player_name:
            return self.player_name

        return str(player_id)


def format_outgoing_packet(packet: bytes) -> str:
    """Форматирует бинарный исходящий пакет для debug-панели."""
    return f"{len(packet)} bytes | {packet.hex(' ')}"


def format_incoming_packet(packet: object) -> str:
    """Форматирует входящий бинарный пакет для debug-панели."""
    return repr(packet)


def build_debug_entry(message: str) -> str:
    """Добавляет к debug-сообщению текущее локальное время."""
    timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    return f"[{timestamp}] {message}"


def wrap_debug_lines(
    font: pygame.font.Font,
    text: str,
    max_width: int,
) -> list[str]:
    """Разбивает debug-строку на несколько строк по доступной ширине."""
    if not text:
        return [""]

    wrapped_lines: list[str] = []
    current_line = ""

    for char in text:
        candidate = f"{current_line}{char}"
        if current_line and font.size(candidate)[0] > max_width:
            wrapped_lines.append(current_line)
            current_line = char
            continue

        current_line = candidate

    if current_line:
        wrapped_lines.append(current_line)

    return wrapped_lines


async def server_read_loop(
    reader: asyncio.StreamReader,
    state: ClientState,
) -> None:
    """Читает бинарные пакеты сервера и применяет их к локальному состоянию."""
    try:
        while True:
            packet = await read_server_packet(reader)
            state.add_incoming_debug_message(
                build_debug_entry(format_incoming_packet(packet)),
            )
            _apply_server_packet(state, packet)
    except asyncio.IncompleteReadError:
        state.status = "server connection closed"
    except ValueError as error:
        state.status = f"protocol error: {error}"


def _apply_server_packet(state: ClientState, packet: object) -> None:
    """Применяет бинарный пакет сервера к локальному состоянию."""
    if isinstance(packet, OwnPlayerPacket):
        state.apply_own_player(packet)
        return

    if isinstance(packet, PlayerSpawnPacket):
        state.apply_snapshot_player(packet)
        return

    if isinstance(packet, SnapshotEndPacket):
        state.apply_snapshot_end()
        return

    if isinstance(packet, PlayerSpawnedPacket):
        state.apply_spawned(packet)
        return

    if isinstance(packet, PlayerMoveStartedPacket):
        state.apply_move_started(packet)
        return

    if isinstance(packet, PlayerUpdatedPacket):
        state.apply_updated(packet)
        return

    if isinstance(packet, PlayerTargetChangedPacket):
        state.apply_target_changed(packet)
        return

    if isinstance(packet, PlayerDisconnectedPacket):
        state.apply_disconnected(packet)
        return


def player_color(player: PlayerState, is_own_player: bool) -> tuple[int, int, int]:
    """Возвращает цвет квадрата игрока по состоянию и принадлежности."""
    if player.state == STATE_SITTING:
        return SITTING_PLAYER_COLOR

    if player.state == STATE_WALKING:
        return WALKING_PLAYER_COLOR

    if is_own_player:
        return OWN_PLAYER_COLOR

    return OTHER_PLAYER_COLOR


def game_area_rect(state: ClientState) -> pygame.Rect:
    """Возвращает текущие экранные границы игровой области."""
    if state.debug_enabled:
        return pygame.Rect(
            DEBUG_PANEL_WIDTH,
            0,
            GAME_AREA_WIDTH,
            WINDOW_HEIGHT,
        )

    return pygame.Rect(0, 0, WINDOW_WIDTH, WINDOW_HEIGHT)


def clamp_mouse_to_game_area(game_area_rect: pygame.Rect) -> None:
    """Ограничивает положение курсора пределами игровой области."""
    mouse_x, mouse_y = pygame.mouse.get_pos()
    clamped_x = min(max(mouse_x, game_area_rect.left), game_area_rect.right - 1)
    clamped_y = min(max(mouse_y, game_area_rect.top), game_area_rect.bottom - 1)

    if (clamped_x, clamped_y) != (mouse_x, mouse_y):
        pygame.mouse.set_pos((clamped_x, clamped_y))


def draw_grid(
    screen: pygame.Surface,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> None:
    """Рисует фоновую сетку игрового поля."""
    start_x = -round(camera.offset_x) % GRID_STEP
    start_y = -round(camera.offset_y) % GRID_STEP

    for x in range(start_x, game_area_rect.width, GRID_STEP):
        screen_x = game_area_rect.left + x
        pygame.draw.line(screen, GRID_COLOR, (screen_x, 0), (screen_x, WINDOW_HEIGHT))

    for y in range(start_y, WINDOW_HEIGHT, GRID_STEP):
        pygame.draw.line(
            screen,
            GRID_COLOR,
            (game_area_rect.left, y),
            (game_area_rect.right, y),
        )


def draw_player(
    screen: pygame.Surface,
    font: pygame.font.Font,
    player: PlayerState,
    is_own_player: bool,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> None:
    """Рисует игрока квадратом и добавляет короткую подпись."""
    rect = pygame.Rect(0, 0, PLAYER_SIZE, PLAYER_SIZE)
    screen_x, screen_y = camera.world_to_screen(player.x, player.y)
    rect.center = (game_area_rect.left + screen_x, screen_y)
    pygame.draw.rect(screen, player_color(player, is_own_player), rect)

    if player.is_moving():
        target_x, target_y = camera.world_to_screen(
            player.target_x or 0,
            player.target_y or 0,
        )
        target = (game_area_rect.left + target_x, target_y)
        pygame.draw.line(screen, TARGET_COLOR, rect.center, target, 1)
        pygame.draw.circle(screen, TARGET_COLOR, target, 4)

    label = player.name
    label_surface = font.render(label, True, TEXT_COLOR)
    screen.blit(label_surface, (rect.left, rect.top - 18))


def draw_dashed_line(
    screen: pygame.Surface,
    color: tuple[int, int, int],
    start: tuple[int, int],
    end: tuple[int, int],
    dash_length: int,
    gap_length: int,
) -> None:
    """Рисует пунктирную линию между двумя точками."""
    total_length = dist(start, end)

    if total_length == 0:
        return

    direction_x = (end[0] - start[0]) / total_length
    direction_y = (end[1] - start[1]) / total_length
    current_length = 0.0

    while current_length < total_length:
        dash_start_x = start[0] + direction_x * current_length
        dash_start_y = start[1] + direction_y * current_length
        dash_end_length = min(current_length + dash_length, total_length)
        dash_end_x = start[0] + direction_x * dash_end_length
        dash_end_y = start[1] + direction_y * dash_end_length
        pygame.draw.line(
            screen,
            color,
            (round(dash_start_x), round(dash_start_y)),
            (round(dash_end_x), round(dash_end_y)),
            1,
        )
        current_length += dash_length + gap_length


def draw_target_links(
    screen: pygame.Surface,
    state: ClientState,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> None:
    """Рисует пунктирные связи между игроками по выбранным целям."""
    for player in state.players.values():
        if player.selected_target_type != "player" or player.selected_target_id is None:
            continue

        target_player = state.players.get(player.selected_target_id)

        if target_player is None:
            continue

        start_x, start_y = camera.world_to_screen(player.x, player.y)
        end_x, end_y = camera.world_to_screen(target_player.x, target_player.y)
        draw_dashed_line(
            screen=screen,
            color=TARGET_COLOR,
            start=(game_area_rect.left + start_x, start_y),
            end=(game_area_rect.left + end_x, end_y),
            dash_length=TARGET_LINK_DASH_LENGTH,
            gap_length=TARGET_LINK_GAP_LENGTH,
        )


def player_screen_rect(
    player: PlayerState,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> pygame.Rect:
    """Возвращает экранный прямоугольник игрока."""
    rect = pygame.Rect(0, 0, PLAYER_SIZE, PLAYER_SIZE)
    screen_x, screen_y = camera.world_to_screen(player.x, player.y)
    rect.center = (game_area_rect.left + screen_x, screen_y)
    return rect


def pick_player_at_screen_position(
    state: ClientState,
    camera: CameraState,
    position: tuple[int, int],
    game_area_rect: pygame.Rect,
) -> PlayerState | None:
    """Возвращает игрока под курсором, исключая текущего персонажа."""
    for player_id, player in reversed(list(state.players.items())):
        if player_id == state.your_id:
            continue

        if player_screen_rect(player, camera, game_area_rect).collidepoint(position):
            return player

    return None


def draw_hud(
    screen: pygame.Surface,
    font: pygame.font.Font,
    state: ClientState,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> None:
    """Рисует служебную информацию и подсказки управления."""
    own_player = state.own_player()

    if own_player is None:
        position_text = "position: unknown"
    else:
        position_text = (
            f"position: {round(own_player.x)} {round(own_player.y)} "
            f"name: {own_player.name} "
            f"state: {own_player.state} speed: {own_player.speed}"
        )

    lines = [
        f"status: {state.status}",
        position_text,
        f"camera: {round(camera.offset_x)} {round(camera.offset_y)}",
        (
            "RMB: run/select target | Shift+RMB: walk/copy target | W: stand | S: sit | "
            "C: center | Ctrl+C: copy incoming | F3: debug | mouse grabbed | Esc: exit"
        ),
    ]

    y = 8
    for line in lines:
        surface = font.render(line, True, TEXT_COLOR)
        screen.blit(surface, (game_area_rect.left + 8, y))
        y += surface.get_height() + 4


def draw_debug_panel(
    screen: pygame.Surface,
    font: pygame.font.Font,
    panel_rect: pygame.Rect,
    title: str,
    messages: list[str],
) -> None:
    """Рисует одну боковую debug-панель с переносом длинных строк."""
    pygame.draw.rect(screen, DEBUG_PANEL_COLOR, panel_rect)

    title_surface = font.render(title, True, TEXT_COLOR)
    screen.blit(
        title_surface,
        (panel_rect.left + DEBUG_PANEL_PADDING, panel_rect.top + DEBUG_PANEL_PADDING),
    )

    y = (
        panel_rect.top
        + DEBUG_PANEL_PADDING
        + title_surface.get_height()
        + DEBUG_PANEL_HEADER_GAP
    )
    content_width = panel_rect.width - DEBUG_PANEL_PADDING * 2
    visible_messages = messages or ["no messages"]

    for message in visible_messages[-DEBUG_MAX_MESSAGES:]:
        wrapped_lines = wrap_debug_lines(font, message, content_width)

        for wrapped_line in wrapped_lines:
            if y + font.get_height() > panel_rect.bottom - DEBUG_PANEL_PADDING:
                return

            surface = font.render(wrapped_line, True, DEBUG_TEXT_COLOR)
            screen.blit(surface, (panel_rect.left + DEBUG_PANEL_PADDING, y))
            y += surface.get_height() + DEBUG_PANEL_LINE_GAP

        y += DEBUG_PANEL_LINE_GAP


def draw_debug_panels(
    screen: pygame.Surface,
    font: pygame.font.Font,
    state: ClientState,
) -> None:
    """Рисует боковые debug-панели для входящих и исходящих сообщений."""
    if not state.debug_enabled:
        return

    left_panel_rect = pygame.Rect(
        0,
        0,
        DEBUG_PANEL_WIDTH,
        WINDOW_HEIGHT,
    )
    right_panel_rect = pygame.Rect(
        WINDOW_WIDTH - DEBUG_PANEL_WIDTH,
        0,
        DEBUG_PANEL_WIDTH,
        WINDOW_HEIGHT,
    )

    draw_debug_panel(
        screen=screen,
        font=font,
        panel_rect=left_panel_rect,
        title="incoming debug (F3)",
        messages=state.incoming_debug_messages,
    )
    draw_debug_panel(
        screen=screen,
        font=font,
        panel_rect=right_panel_rect,
        title="outgoing debug (F3)",
        messages=state.outgoing_debug_messages,
    )


def draw_crosshair_cursor(screen: pygame.Surface) -> None:
    """Рисует кастомный курсор в виде перекрестия."""
    x, y = pygame.mouse.get_pos()
    pygame.draw.line(
        screen,
        CURSOR_COLOR,
        (x - CURSOR_CROSSHAIR_SIZE, y),
        (x - CURSOR_CROSSHAIR_GAP, y),
        1,
    )
    pygame.draw.line(
        screen,
        CURSOR_COLOR,
        (x + CURSOR_CROSSHAIR_GAP, y),
        (x + CURSOR_CROSSHAIR_SIZE, y),
        1,
    )
    pygame.draw.line(
        screen,
        CURSOR_COLOR,
        (x, y - CURSOR_CROSSHAIR_SIZE),
        (x, y - CURSOR_CROSSHAIR_GAP),
        1,
    )
    pygame.draw.line(
        screen,
        CURSOR_COLOR,
        (x, y + CURSOR_CROSSHAIR_GAP),
        (x, y + CURSOR_CROSSHAIR_SIZE),
        1,
    )
    pygame.draw.circle(screen, CURSOR_COLOR, (x, y), 2, 1)


def enable_mouse_capture() -> None:
    """Захватывает мышь окном и скрывает системный курсор."""
    pygame.event.set_grab(True)
    pygame.mouse.set_visible(False)


def disable_mouse_capture() -> None:
    """Освобождает мышь и возвращает системный курсор."""
    pygame.event.set_grab(False)
    pygame.mouse.set_visible(True)


def draw_world(
    screen: pygame.Surface,
    font: pygame.font.Font,
    state: ClientState,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> None:
    """Рисует текущее состояние мира в окне pygame."""
    screen.fill(BACKGROUND_COLOR)
    pygame.draw.rect(
        screen,
        BACKGROUND_COLOR,
        game_area_rect,
    )
    draw_grid(screen, camera, game_area_rect)
    draw_target_links(screen, state, camera, game_area_rect)

    for player_id, player in state.players.items():
        draw_player(
            screen=screen,
            font=font,
            player=player,
            is_own_player=player_id == state.your_id,
            camera=camera,
            game_area_rect=game_area_rect,
        )

    draw_hud(screen, font, state, camera, game_area_rect)


async def send_packet(writer: asyncio.StreamWriter, packet: bytes) -> None:
    """Отправляет TCP-пакет серверу и дожидается сброса буфера."""
    writer.write(packet)
    await writer.drain()


async def send_packet_with_debug(
    writer: asyncio.StreamWriter,
    packet: bytes,
    state: ClientState,
) -> None:
    """Отправляет TCP-пакет серверу и сохраняет его в исходящий debug-журнал."""
    state.add_outgoing_debug_message(
        build_debug_entry(format_outgoing_packet(packet))
    )
    await send_packet(writer, packet)


def copy_text_to_clipboard(text: str) -> bool:
    """Копирует текст в системный буфер обмена через pygame.scrap."""
    if not pygame.scrap.get_init():
        return False

    pygame.scrap.put(CLIPBOARD_MIME_TEXT, text.encode("utf-8"))
    return True


async def handle_pygame_event(
    event: pygame.event.Event,
    writer: asyncio.StreamWriter,
    state: ClientState,
    camera: CameraState,
    game_area_rect: pygame.Rect,
) -> bool:
    """Обрабатывает событие pygame и возвращает признак выхода."""
    if event.type == pygame.QUIT:
        return True

    if event.type == pygame.KEYDOWN:
        modifiers = pygame.key.get_mods()
        is_command_copy = event.key == pygame.K_c and bool(modifiers & pygame.KMOD_CTRL)

        if event.key == pygame.K_ESCAPE:
            return True

        if event.key == pygame.K_F3:
            state.toggle_debug()
            return False

        if is_command_copy:
            if copy_text_to_clipboard(state.copy_incoming_debug_messages()):
                state.add_outgoing_debug_message(
                    build_debug_entry("incoming debug copied to clipboard"),
                )
            else:
                state.add_outgoing_debug_message(
                    build_debug_entry("clipboard is unavailable"),
                )
            return False

        if event.key == pygame.K_c:
            camera.center_on_player(state.own_player(), game_area_rect.width)
            return False

        if state.status != STATUS_CONNECTED:
            return False

        if event.key == pygame.K_w:
            await send_packet_with_debug(writer, build_state_packet("stand"), state)
            return False

        if event.key == pygame.K_s:
            await send_packet_with_debug(writer, build_state_packet("sit"), state)
            return False

    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
        if state.status != STATUS_CONNECTED:
            return False

        hovered_player = pick_player_at_screen_position(
            state,
            camera,
            event.pos,
            game_area_rect,
        )
        modifiers = pygame.key.get_mods()
        is_shift_pressed = bool(modifiers & pygame.KMOD_SHIFT)

        if hovered_player is not None:
            if is_shift_pressed:
                if (
                    hovered_player.selected_target_type is not None
                    and hovered_player.selected_target_id is not None
                ):
                    await send_packet_with_debug(
                        writer,
                        build_select_target_packet(
                            hovered_player.selected_target_type,
                            hovered_player.selected_target_id,
                        ),
                        state,
                    )
                else:
                    await send_packet_with_debug(
                        writer,
                        build_clear_target_packet(),
                        state,
                    )
            else:
                await send_packet_with_debug(
                    writer,
                    build_select_target_packet("player", hovered_player.id),
                    state,
                )
            return False

        if not game_area_rect.collidepoint(event.pos):
            return False

        x, y = camera.screen_to_world(
            event.pos[0] - game_area_rect.left,
            event.pos[1],
        )
        movement = MOVEMENT_WALK if is_shift_pressed else DEFAULT_MOVEMENT
        await send_packet_with_debug(
            writer,
            build_move_packet(x, y, movement),
            state,
        )

    return False


def trim_name_input(raw_value: str) -> str:
    """Ограничивает строку имени максимально допустимым размером в UTF-8."""
    result = ""

    for char in raw_value:
        candidate = f"{result}{char}"

        if len(candidate.encode("utf-8")) > MAX_NAME_BYTES:
            break

        result = candidate

    return result


def format_name_validation_error(error: ValueError) -> str:
    """Преобразует ошибку проверки имени в текст для интерфейса."""
    message = str(error)

    if "must not be empty" in message:
        return "Имя не должно быть пустым"

    if "only whitespace" in message:
        return "Имя не может состоять только из пробелов"

    if "at most" in message:
        return f"Имя должно быть не длиннее {MAX_NAME_BYTES} байт в UTF-8"

    return message


def draw_name_prompt(
    screen: pygame.Surface,
    title_font: pygame.font.Font,
    text_font: pygame.font.Font,
    input_value: str,
    error_message: str | None,
) -> None:
    """Рисует экран ввода имени игрока перед подключением к серверу."""
    screen.fill(BACKGROUND_COLOR)

    title_surface = title_font.render(NAME_SCREEN_TITLE, True, TEXT_COLOR)
    hint_surface = text_font.render(NAME_SCREEN_HINT, True, NAME_SCREEN_HINT_COLOR)
    input_rect = pygame.Rect(
        (WINDOW_WIDTH - NAME_INPUT_WIDTH) // 2,
        WINDOW_HEIGHT // 2 - NAME_INPUT_HEIGHT // 2,
        NAME_INPUT_WIDTH,
        NAME_INPUT_HEIGHT,
    )
    title_x = (WINDOW_WIDTH - title_surface.get_width()) // 2
    hint_x = (WINDOW_WIDTH - hint_surface.get_width()) // 2
    screen.blit(title_surface, (title_x, input_rect.top - 90))
    screen.blit(hint_surface, (hint_x, input_rect.top - 52))

    pygame.draw.rect(screen, NAME_INPUT_BACKGROUND, input_rect, border_radius=8)
    pygame.draw.rect(
        screen,
        NAME_INPUT_BORDER_ACTIVE,
        input_rect,
        width=2,
        border_radius=8,
    )

    visible_value = input_value or NAME_PLACEHOLDER
    value_color = TEXT_COLOR if input_value else NAME_SCREEN_HINT_COLOR
    value_surface = text_font.render(visible_value, True, value_color)
    screen.blit(
        value_surface,
        (
            input_rect.left + 12,
            input_rect.centery - value_surface.get_height() // 2,
        ),
    )

    if error_message:
        error_surface = text_font.render(
            error_message,
            True,
            NAME_SCREEN_ERROR_COLOR,
        )
        error_x = (WINDOW_WIDTH - error_surface.get_width()) // 2
        screen.blit(error_surface, (error_x, input_rect.bottom + 16))


async def prompt_player_name() -> str | None:
    """Запускает окно ввода имени и возвращает подтвержденное значение."""
    pygame.init()
    screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
    pygame.display.set_caption("Game client")
    pygame.key.start_text_input()
    title_font = pygame.font.Font(None, 44)
    text_font = pygame.font.Font(None, 30)
    clock = pygame.time.Clock()
    input_value = ""
    error_message: str | None = None

    try:
        while True:
            clock.tick(CLIENT_FPS)

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return None

                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        return None

                    if event.key == pygame.K_RETURN:
                        try:
                            validate_player_name(input_value)
                        except ValueError as error:
                            error_message = format_name_validation_error(error)
                        else:
                            return input_value
                        continue

                    if event.key == pygame.K_BACKSPACE:
                        input_value = input_value[:-1]
                        error_message = None
                        continue

                if event.type == pygame.TEXTINPUT:
                    input_value = trim_name_input(f"{input_value}{event.text}")
                    error_message = None

            draw_name_prompt(
                screen=screen,
                title_font=title_font,
                text_font=text_font,
                input_value=input_value,
                error_message=error_message,
            )
            pygame.display.flip()
            await asyncio.sleep(0)
    finally:
        pygame.key.stop_text_input()
        pygame.quit()


def positive_int(raw_value: str) -> int:
    """Разбирает положительное целое число из аргумента командной строки."""
    value = int(raw_value)

    if value <= 0:
        raise argparse.ArgumentTypeError("value must be positive")

    return value


def ip_address_value(raw_value: str) -> str:
    """Проверяет, что аргумент командной строки является корректным IP-адресом."""
    try:
        return str(ipaddress.ip_address(raw_value))
    except ValueError as error:
        raise argparse.ArgumentTypeError("host must be a valid IP address") from error


def port_value(raw_value: str) -> int:
    """Проверяет, что аргумент командной строки является допустимым TCP-портом."""
    value = int(raw_value)

    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("port must be in range 1..65535")

    return value


def build_arg_parser() -> argparse.ArgumentParser:
    """Создает парсер аргументов командной строки pygame-клиента."""
    parser = argparse.ArgumentParser(
        description="Запускает pygame TCP-клиент.",
    )
    parser.add_argument("--host", type=ip_address_value, required=True)
    parser.add_argument("--port", type=port_value, required=True)
    return parser


def config_from_args(args: argparse.Namespace) -> ClientConfig:
    """Создает настройки клиента из аргументов командной строки."""
    return ClientConfig(
        host=args.host,
        port=args.port,
    )


async def pygame_loop(
    writer: asyncio.StreamWriter,
    state: ClientState,
) -> None:
    """Запускает основной цикл окна pygame."""
    pygame.init()
    screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
    pygame.display.set_caption("Game client")
    pygame.scrap.init()
    enable_mouse_capture()
    clock = pygame.time.Clock()
    font = pygame.font.Font(None, 22)
    debug_font = pygame.font.Font(None, DEBUG_FONT_SIZE)
    camera = CameraState()
    running = True

    try:
        while running:
            delta_seconds = clock.tick(CLIENT_FPS) / 1000
            current_game_area_rect = game_area_rect(state)
            clamp_mouse_to_game_area(current_game_area_rect)

            for event in pygame.event.get():
                if await handle_pygame_event(
                    event,
                    writer,
                    state,
                    camera,
                    current_game_area_rect,
                ):
                    running = False

            current_game_area_rect = game_area_rect(state)
            clamp_mouse_to_game_area(current_game_area_rect)
            camera.center_on_player_once(
                state.own_player(),
                current_game_area_rect.width,
            )
            camera.tick(delta_seconds, current_game_area_rect)
            state.tick(delta_seconds)
            draw_world(screen, font, state, camera, current_game_area_rect)
            draw_debug_panels(screen, debug_font, state)
            draw_crosshair_cursor(screen)
            pygame.display.flip()
            await asyncio.sleep(0)
    finally:
        disable_mouse_capture()
        pygame.quit()


async def main() -> None:
    """Разбирает CLI-аргументы и запускает pygame-клиент."""
    parser = build_arg_parser()
    config = config_from_args(parser.parse_args())
    player_name = await prompt_player_name()

    if player_name is None:
        return

    state = ClientState()
    state.set_player_name(player_name)
    state.status = STATUS_CONNECTING
    reader, writer = await asyncio.open_connection(
        config.host,
        config.port,
    )
    state.status = STATUS_WAITING_FOR_WORLD
    await send_packet_with_debug(writer, build_set_name_packet(player_name), state)

    reader_task = asyncio.create_task(server_read_loop(reader, state))

    try:
        await pygame_loop(writer, state)
    finally:
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        writer.close()
        await writer.wait_closed()


def run() -> None:
    """Запускает pygame-клиент из console script."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
