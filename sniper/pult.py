"""Графический пульт kazcoins sniper. Запуск: python pult.py"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import socket
import sys
from contextlib import suppress
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))    # собрано в один файл программы
WINDOWS = sys.platform.startswith("win")

WORDS = {"global.ok": "Закрыть", "global.cancel": "Отмена", "global.quit": "Закрыть"}


def free_port() -> int:
    """Порт выбирает система, поэтому два пульта не спорят за один."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def give_streams():
    """Без чёрного окна печатать некуда, а сервер без вывода не запускается: пишем в файл."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.stdout is None or sys.stderr is None:
        from kazbot.osutil import home
        out = open(home() / "pult-output.log", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout, sys.stderr = sys.stdout or out, sys.stderr or out


def close_splash():
    """Заставка есть только у собранной программы."""
    with suppress(Exception):
        import pyi_splash
        pyi_splash.close()


def main():
    ap = argparse.ArgumentParser(description="Пульт kazcoins sniper")
    ap.add_argument("--web", action="store_true", help="открыть в браузере, а не в своём окне")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-show", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    from panel.window import can_open, fit_screen, guard_close
    if not args.web and not can_open():
        close_splash()
        sys.exit(1)

    from nicegui import app, ui

    from panel.app import setup

    setup()
    common = dict(host="127.0.0.1", port=args.port or free_port(), title="kazcoins sniper",
                  language="ru", reload=False, show_welcome_message=False,
                  favicon=str(Path(__file__).with_name("panel") / "icon.ico"))
    if args.web:
        close_splash()
        ui.run(show=not args.no_show, **common)
        return
    app.native.on("shown", close_splash)
    app.native.start_args.update(func=guard_close, localization=WORDS)
    app.native.window_args.update(min_size=(720, 600), background_color="#EDF0F2")
    if WINDOWS:
        app.native.window_args.update(fit_screen())
    ui.run(native=True, window_size=(1180, 820), **common)


def run_on_windows() -> int:
    """Чёрного окна нет, поэтому об ошибке говорит системное сообщение."""
    # Окно и бот запускаются из этой же программы, заставка им не нужна.
    os.environ["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] = "1"
    try:
        give_streams()
        main()
        return 0
    except Exception:
        import traceback
        traceback.print_exc()
        close_splash()
        from kazbot.osutil import home
        from panel.window import say
        say(f"Программа закрылась с ошибкой. Отправьте автору этот файл:\n\n{home() / 'pult-output.log'}")
        return 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if FROZEN and sys.argv[1:2] == ["--bot"]:       # собранная программа одна на всё: это бот
        del sys.argv[1]
        import sniper
        sys.exit(sniper.main())
if __name__ in {"__main__", "__mp_main__"}:
    if sys.version_info < (3, 11):
        sys.exit("Пульту нужен Python 3.11 или новее")
    if WINDOWS and __name__ == "__main__":
        sys.exit(run_on_windows())
    main()
