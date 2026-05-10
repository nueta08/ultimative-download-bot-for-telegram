#!/usr/bin/env python3
"""
Запускатор для Telegram Download Bot.
Запускает бота и worker'ы в отдельных процессах.

Использование:
    python3 run.py
    или
    ./run.py
"""
import asyncio
import json
import logging
import multiprocessing
import os
import re
import shutil
import signal
import socket
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired, run
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

# Добавляем корневую директорию в PYTHONPATH
ROOT_DIR = Path(__file__).parent
sys.path.insert(0, str(ROOT_DIR))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Количество worker'ов
NUM_WORKERS = int(os.getenv("NUM_WORKERS", "5"))

processes = []
parent_pid: int | None = None


def restart_with_virtualenv() -> None:
    """Перезапускает скрипт через локальное виртуальное окружение, если оно есть."""
    venv_python = ROOT_DIR / ".venv" / "bin" / "python3"
    if not venv_python.exists():
        venv_python = ROOT_DIR / "venv" / "bin" / "python3"

    if venv_python.exists() and Path(sys.executable).resolve() != venv_python.resolve():
        print(f"Перезапуск с виртуальным окружением: {venv_python}")
        os.execv(str(venv_python), [str(venv_python)] + sys.argv)


def get_env_value(name: str) -> str | None:
    """Возвращает значение переменной из окружения или из локального .env."""
    value = os.getenv(name)
    if value is not None:
        return value

    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return None

    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, raw_value = stripped.split("=", 1)
        if key.strip() == name:
            return raw_value.strip().strip("\"'")
    return None


def split_bot_tokens(value: str | None) -> list[str]:
    if not value:
        return []
    return [token for token in re.split(r"[\s,;]+", value.strip()) if token]


def get_env_bot_token_pairs() -> list[tuple[str, str]]:
    tokens: list[str] = []
    seen: set[str] = set()
    raw_tokens = [
        get_env_value("BOT_TOKEN"),
        get_env_value("BOT_TOKEN_2"),
        get_env_value("BOT_TOKEN_3"),
        get_env_value("BOT_TOKEN_4"),
        *split_bot_tokens(get_env_value("BOT_TOKENS")),
    ]

    for token in raw_tokens:
        if not token or token in seen:
            continue
        seen.add(token)
        tokens.append(token)

    return [(str(index), token) for index, token in enumerate(tokens[:4], start=1)]


def first_env_bot_token() -> str | None:
    pairs = get_env_bot_token_pairs()
    if not pairs:
        return None
    return pairs[0][1]


def local_bot_api_url(url: str | None) -> str | None:
    """Возвращает URL только для локального Bot API."""
    if not url:
        return None

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return url
    return None


def is_tcp_port_open(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if host is None:
        return False

    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def wait_for_bot_api(url: str, timeout_seconds: int = 30) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if is_tcp_port_open(url):
            return True
        time.sleep(0.2)
    return is_tcp_port_open(url)


def is_bot_api_http_healthy(url: str, bot_token: str, timeout_seconds: int = 5) -> bool:
    """Проверяет, что локальный Bot API не просто открыл порт, а отвечает на getMe."""
    request_url = f"{url.rstrip('/')}/bot{bot_token}/getMe"
    try:
        with urlopen(request_url, timeout=timeout_seconds) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, TimeoutError, URLError, json.JSONDecodeError):
        return False

    return bool(payload.get("ok"))


def wait_for_bot_api_health(
    url: str,
    bot_token: str,
    timeout_seconds: int = 30,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if is_bot_api_http_healthy(url, bot_token):
            return True
        time.sleep(0.2)
    return is_bot_api_http_healthy(url, bot_token)


def screen_session_ids(session_name: str) -> list[str]:
    if not shutil.which("screen"):
        return []

    result = run(["screen", "-ls"], capture_output=True, text=True, check=False)
    suffix = f".{session_name}"
    ids: list[str] = []
    for row in result.stdout.splitlines():
        first_column = row.strip().split(None, 1)[0] if row.strip() else ""
        if not first_column.endswith(suffix):
            continue
        pid_text = first_column.split(".", 1)[0]
        if pid_text.isdigit():
            ids.append(first_column)
    return ids


def is_docker_healthy(timeout_seconds: int = 8) -> bool:
    if not shutil.which("docker"):
        return False

    try:
        result = run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
    except (OSError, TimeoutExpired):
        return False

    return result.returncode == 0


def can_start_local_bot_api() -> bool:
    if shutil.which("telegram-bot-api"):
        return True
    return is_docker_healthy()


def stop_local_bot_api_instances() -> None:
    """Останавливает известные локальные экземпляры Telegram Bot API перед перезапуском."""
    for session_id in screen_session_ids("tg_bot_api"):
        run(["screen", "-S", session_id, "-X", "quit"], check=False)

    if is_docker_healthy():
        with suppress(TimeoutExpired):
            run(
                ["docker", "rm", "-f", "telegram-bot-api"],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )


def stale_run_process_groups(
    ps_rows: list[str],
    current_pid: int,
    current_pgid: int,
) -> set[int]:
    stale_groups: set[int] = set()
    for row in ps_rows:
        parts = row.strip().split(None, 3)
        if len(parts) < 4:
            continue

        pid_text, _ppid_text, pgid_text, command = parts
        if "run.py" not in command:
            continue

        try:
            pid = int(pid_text)
            pgid = int(pgid_text)
        except ValueError:
            continue

        if pid == current_pid or pgid == current_pgid:
            continue

        stale_groups.add(pgid)
    return stale_groups


def stop_existing_run_instances() -> None:
    """Останавливает старые локальные run.py, чтобы не было второго polling."""
    result = run(
        ["ps", "-axo", "pid=,ppid=,pgid=,command="],
        capture_output=True,
        text=True,
        check=False,
    )
    groups = stale_run_process_groups(
        result.stdout.splitlines(),
        current_pid=os.getpid(),
        current_pgid=os.getpgrp(),
    )
    if not groups:
        return

    for pgid in groups:
        with suppress(ProcessLookupError, PermissionError):
            logger.info("Останавливаем старый run.py process group: %s", pgid)
            os.killpg(pgid, signal.SIGTERM)

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        result = run(
            ["ps", "-axo", "pid=,ppid=,pgid=,command="],
            capture_output=True,
            text=True,
            check=False,
        )
        still_alive = stale_run_process_groups(
            result.stdout.splitlines(),
            current_pid=os.getpid(),
            current_pgid=os.getpgrp(),
        )
        if not (still_alive & groups):
            return
        time.sleep(0.1)


class BotApiStartupError(RuntimeError):
    pass


def ensure_local_bot_api_running() -> None:
    bot_api_url = local_bot_api_url(get_env_value("BOT_API_SERVER"))
    if bot_api_url is None:
        return
    bot_token = first_env_bot_token()

    if is_tcp_port_open(bot_api_url):
        if bot_token and is_bot_api_http_healthy(bot_api_url, bot_token):
            logger.info("Локальный Telegram Bot API уже доступен: %s", bot_api_url)
            return

        if not can_start_local_bot_api():
            raise BotApiStartupError(
                "Локальный Telegram Bot API не отвечает, а Docker/Colima сейчас недоступен. "
                "Перезапусти Docker/Colima и запусти dwbot снова."
            )

        logger.warning(
            "Локальный Telegram Bot API открыл порт, но не отвечает на getMe. Перезапускаем..."
        )
        stop_local_bot_api_instances()

    start_script = ROOT_DIR / "scripts" / "start_bot_api.sh"
    if not start_script.exists():
        raise BotApiStartupError(f"BOT_API_SERVER={bot_api_url}, но {start_script} не найден")

    if not can_start_local_bot_api():
        raise BotApiStartupError(
            "Не удалось запустить локальный Telegram Bot API: Docker/Colima недоступен. "
            "Перезапусти Docker/Colima и запусти dwbot снова."
        )

    logger.info("Запускаем локальный Telegram Bot API: %s", bot_api_url)
    try:
        run([str(start_script)], cwd=ROOT_DIR, check=True)
    except CalledProcessError as exc:
        raise BotApiStartupError(
            f"Не удалось запустить локальный Telegram Bot API (код {exc.returncode})"
        ) from exc

    if bot_token:
        if not wait_for_bot_api_health(bot_api_url, bot_token):
            raise BotApiStartupError(
                f"Локальный Telegram Bot API не отвечает на getMe: {bot_api_url}"
            )
        return

    if not wait_for_bot_api(bot_api_url):
        raise BotApiStartupError(f"Локальный Telegram Bot API не поднялся на {bot_api_url}")


def run_bot(bot_token_key: str, bot_token: str):
    """Запускает бота."""
    from app.bot.main import main as bot_main

    with suppress(KeyboardInterrupt):
        asyncio.run(bot_main(bot_token_key=bot_token_key, bot_token=bot_token))


def run_worker(worker_id: int):
    """Запускает worker."""
    from app.worker.main import main as worker_main

    with suppress(KeyboardInterrupt):
        asyncio.run(worker_main())


def start_worker_process(worker_id: int) -> multiprocessing.Process:
    process = multiprocessing.Process(
        target=run_worker,
        args=(worker_id,),
        name=f"worker-{worker_id}",
    )
    process.start()
    logger.info("Worker %s запущен (PID: %s)", worker_id, process.pid)
    return process


def start_bot_process(bot_token_key: str, bot_token: str) -> multiprocessing.Process:
    process = multiprocessing.Process(
        target=run_bot,
        args=(bot_token_key, bot_token),
        name=f"bot-{bot_token_key}",
    )
    process.start()
    logger.info("Bot %s запущен (PID: %s)", bot_token_key, process.pid)
    return process


def signal_handler(signum, frame):
    """Обработчик сигналов для graceful shutdown."""
    logger.info("Получен сигнал завершения, останавливаем процессы...")
    stop_child_processes(processes, parent_pid=parent_pid, current_pid=os.getpid())
    sys.exit(0)


def stop_child_processes(process_list, parent_pid: int | None, current_pid: int) -> None:
    """Останавливает дочерние процессы только из родительского процесса."""
    if parent_pid is None or current_pid != parent_pid:
        return

    for process in process_list:
        if process.is_alive():
            process.terminate()


def main():
    """Главная функция запуска."""
    global parent_pid
    parent_pid = os.getpid()
    logger.info("Запуск Telegram Download Bot...")
    bot_token_pairs = get_env_bot_token_pairs()
    if not bot_token_pairs:
        logger.error("Не найден BOT_TOKEN, BOT_TOKENS или BOT_TOKEN_2..BOT_TOKEN_4")
        sys.exit(1)
    bot_tokens_by_key = dict(bot_token_pairs)

    stop_existing_run_instances()

    # Регистрируем обработчики сигналов
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Bot API нужен только ботам — поднимаем его в фоне, а worker'ов
    # стартуем сразу: они зависят только от Redis.
    bot_api_error: list[BaseException] = []

    def _bring_up_bot_api() -> None:
        try:
            ensure_local_bot_api_running()
        except BaseException as exc:
            bot_api_error.append(exc)

    bot_api_thread = threading.Thread(target=_bring_up_bot_api, daemon=True)
    bot_api_thread.start()

    # Запускаем worker'ы (Redis-only, не зависят от Bot API)
    for i in range(1, NUM_WORKERS + 1):
        processes.append(start_worker_process(i))

    # Дожидаемся готовности Bot API перед стартом ботов
    bot_api_thread.join()
    if bot_api_error:
        logger.error("Bot API не запустился: %s", bot_api_error[0])
        for process in processes:
            if process.is_alive():
                process.terminate()
        sys.exit(1)

    # Запускаем ботов
    for bot_token_key, bot_token in bot_token_pairs:
        processes.append(start_bot_process(bot_token_key, bot_token))

    logger.info(
        "Все процессы запущены. Bots: %s, workers: %s.",
        len(bot_token_pairs),
        NUM_WORKERS,
    )

    # Следим за дочерними процессами и поднимаем их заново после случайного падения.
    try:
        while True:
            time.sleep(1)
            for index, process in enumerate(processes):
                if process.is_alive():
                    continue

                exitcode = process.exitcode
                logger.warning(
                    "Process %s завершился (exitcode=%s). Перезапускаем...",
                    process.name,
                    exitcode,
                )

                if process.name.startswith("bot-"):
                    bot_token_key = process.name.removeprefix("bot-")
                    bot_token = bot_tokens_by_key.get(bot_token_key)
                    if bot_token is None:
                        logger.error("Не могу перезапустить %s: токен не найден", process.name)
                        continue
                    ensure_local_bot_api_running()
                    processes[index] = start_bot_process(bot_token_key, bot_token)
                    continue

                if process.name.startswith("worker-"):
                    worker_id = int(process.name.removeprefix("worker-"))
                    processes[index] = start_worker_process(worker_id)
    except KeyboardInterrupt:
        logger.info("Получен Ctrl+C, останавливаем процессы...")
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
                if process.is_alive():
                    process.kill()


if __name__ == "__main__":
    restart_with_virtualenv()
    main()
