import argparse
import asyncio
import ipaddress
import random
import string
from dataclasses import dataclass

from shared.protocol import (
    OwnPlayerPacket,
    SnapshotEndPacket,
    build_move_packet,
    build_set_name_packet,
    build_state_packet,
    read_server_packet,
)

DEFAULT_MIN_COORDINATE = -10000
DEFAULT_MAX_COORDINATE = 10000
DEFAULT_MIN_DELAY = 1
DEFAULT_MAX_DELAY = 10
DEFAULT_CONNECT_DELAY = 0.02
MOVEMENT_RUN = "run"
MOVEMENT_WALK = "walk"
STATE_COMMANDS = ("stand", "sit")
STATE_COMMAND_CHANCE = 0.08
BOT_NAME_MIN_LENGTH = 8
BOT_NAME_MAX_LENGTH = 12


@dataclass(frozen=True)
class BotConfig:
    """Хранит настройки запуска хаотичных ботов."""

    host: str
    port: int
    count: int
    min_coordinate: int
    max_coordinate: int
    min_delay: float
    max_delay: float
    connect_delay: float


@dataclass
class BotSessionState:
    """Хранит состояние handshake и входа бота в игровой мир."""

    is_snapshot_complete: bool = False
    own_player_id_received: bool = False

    def mark_packet(self, packet: object) -> None:
        """Обновляет признаки входа в мир по входящему серверному пакету."""
        if isinstance(packet, OwnPlayerPacket):
            self.own_player_id_received = True
            return

        if isinstance(packet, SnapshotEndPacket):
            self.is_snapshot_complete = True

    def is_ready_for_actions(self) -> bool:
        """Возвращает признак завершенного входа бота в игровой мир."""
        return self.own_player_id_received and self.is_snapshot_complete


def random_coordinate(config: BotConfig) -> int:
    """Возвращает случайную координату в настроенном диапазоне."""
    return random.randint(config.min_coordinate, config.max_coordinate)


def random_movement() -> str:
    """Возвращает случайный режим движения."""
    return random.choice((MOVEMENT_RUN, MOVEMENT_WALK))


def random_delay(config: BotConfig) -> float:
    """Возвращает случайную задержку между действиями бота."""
    return random.uniform(config.min_delay, config.max_delay)


def random_name() -> str:
    """Генерирует случайное имя бота из латинских букв."""
    length = random.randint(BOT_NAME_MIN_LENGTH, BOT_NAME_MAX_LENGTH)
    return "".join(random.choice(string.ascii_lowercase) for _ in range(length))


async def read_server_messages(
    bot_id: int,
    reader: asyncio.StreamReader,
    session_state: BotSessionState,
) -> None:
    """Читает бинарные пакеты сервера, чтобы TCP-буфер клиента не переполнялся."""
    try:
        while True:
            packet = await read_server_packet(reader)
            session_state.mark_packet(packet)
    except asyncio.IncompleteReadError:
        print(f"bot {bot_id}: server connection closed")
        raise
    except ValueError as error:
        print(f"bot {bot_id}: protocol error: {error}")
        raise


async def send_random_action(
    writer: asyncio.StreamWriter,
    config: BotConfig,
) -> None:
    """Отправляет случайное действие бота на сервер."""
    if random.random() < STATE_COMMAND_CHANCE:
        writer.write(build_state_packet(random.choice(STATE_COMMANDS)))
    else:
        writer.write(
            build_move_packet(
                x=random_coordinate(config),
                y=random_coordinate(config),
                movement=random_movement(),
            )
        )

    await writer.drain()


async def run_bot(bot_id: int, config: BotConfig) -> None:
    """Запускает одного бота с хаотичным движением."""
    bot_name = random_name()
    session_state = BotSessionState()
    reader, writer = await asyncio.open_connection(config.host, config.port)
    read_task = asyncio.create_task(read_server_messages(bot_id, reader, session_state))
    writer.write(build_set_name_packet(bot_name))
    await writer.drain()
    print(f"bot {bot_id}: connected as {bot_name}")

    try:
        while not session_state.is_ready_for_actions():
            if read_task.done():
                read_task.result()

            await asyncio.sleep(0.05)

        while True:
            await send_random_action(writer, config)
            await asyncio.sleep(random_delay(config))
    except (ConnectionError, asyncio.IncompleteReadError, BrokenPipeError):
        print(f"bot {bot_id}: connection lost")
    finally:
        read_task.cancel()
        await asyncio.gather(read_task, return_exceptions=True)
        writer.close()
        await writer.wait_closed()
        print(f"bot {bot_id}: stopped")


async def run_bots(config: BotConfig) -> None:
    """Запускает настроенное количество хаотичных ботов."""
    tasks: list[asyncio.Task[None]] = []

    for bot_id in range(1, config.count + 1):
        tasks.append(asyncio.create_task(run_bot(bot_id, config)))
        await asyncio.sleep(config.connect_delay)

    print(f"started bots: {len(tasks)}")

    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)
        raise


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


def positive_float(raw_value: str) -> float:
    """Разбирает положительное дробное число из аргумента командной строки."""
    value = float(raw_value)

    if value <= 0:
        raise argparse.ArgumentTypeError("value must be positive")

    return value


def build_arg_parser() -> argparse.ArgumentParser:
    """Создает парсер аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description="Запускает TCP-ботов с хаотичным движением.",
    )
    parser.add_argument("--host", type=ip_address_value, required=True)
    parser.add_argument("--port", type=port_value, required=True)
    parser.add_argument("--count", type=positive_int, required=True)
    parser.add_argument(
        "--min-coordinate",
        type=int,
        default=DEFAULT_MIN_COORDINATE,
    )
    parser.add_argument(
        "--max-coordinate",
        type=int,
        default=DEFAULT_MAX_COORDINATE,
    )
    parser.add_argument("--min-delay", type=positive_float, default=DEFAULT_MIN_DELAY)
    parser.add_argument("--max-delay", type=positive_float, default=DEFAULT_MAX_DELAY)
    parser.add_argument(
        "--connect-delay",
        type=positive_float,
        default=DEFAULT_CONNECT_DELAY,
    )
    return parser


def config_from_args(args: argparse.Namespace) -> BotConfig:
    """Создает настройки ботов из аргументов командной строки."""
    if args.min_coordinate > args.max_coordinate:
        raise ValueError("--min-coordinate must be <= --max-coordinate")

    if args.min_delay > args.max_delay:
        raise ValueError("--min-delay must be <= --max-delay")

    return BotConfig(
        host=args.host,
        port=args.port,
        count=args.count,
        min_coordinate=args.min_coordinate,
        max_coordinate=args.max_coordinate,
        min_delay=args.min_delay,
        max_delay=args.max_delay,
        connect_delay=args.connect_delay,
    )


async def main() -> None:
    """Разбирает CLI-аргументы и запускает хаотичных ботов."""
    parser = build_arg_parser()
    config = config_from_args(parser.parse_args())
    await run_bots(config)


def run() -> None:
    """Запускает CLI-скрипт хаотичных ботов."""
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("bots stopped by user")


if __name__ == "__main__":
    run()
