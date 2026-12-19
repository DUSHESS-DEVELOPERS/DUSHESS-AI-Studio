"""Локальный запуск DUSHESS-AI без промежуточного процесса Streamlit."""

import argparse
import signal
import sys
import threading
import time
import webbrowser
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        description="Запуск DUSHESS-AI Studio на этом компьютере."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8501,
        help="Порт сервера. По умолчанию 8501, 0 для автоматического выбора.",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Не открывать браузер."
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Допустимы порты от 0 до 65535.")
    if sys.version_info[:2] != (3, 14):
        parser.error("Для этой сборки нужен Python 3.14. См. инструкцию в README.md.")
    if not Path(__file__).with_name("frontend").joinpath("dist/index.html").is_file():
        parser.error(
            "Интерфейс не собран. В папке frontend выполните npm ci, затем npm run build."
        )
    try:
        import uvicorn
    except ModuleNotFoundError as exc:
        parser.error(
            f"Отсутствует модуль {exc.name}. В окружении проекта выполните python -m pip install . из корня студии."
        )
    server = uvicorn.Server(
        uvicorn.Config(
            "backend.main:app",
            host="127.0.0.1",
            port=args.port,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )

    def launch():
        while not server.started and not server.should_exit:
            time.sleep(0.12)
        if server.started and not server.should_exit:
            port = args.port or server.servers[0].sockets[0].getsockname()[1]
            webbrowser.open(f"http://127.0.0.1:{port}")

    if not args.no_browser:
        threading.Thread(target=launch, daemon=True).start()
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    server.run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nDUSHESS-AI остановлен.")
