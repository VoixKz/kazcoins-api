"""Графический пульт kazcoins sniper. Запуск: python pult.py"""

from __future__ import annotations

import argparse
import socket
import sys


WORDS = {"global.ok": "Закрыть", "global.cancel": "Отмена", "global.quit": "Закрыть"}


def free_port() -> int:
    """Порт выбирает система, поэтому два пульта не спорят за один."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    ap = argparse.ArgumentParser(description="Пульт kazcoins sniper")
    ap.add_argument("--web", action="store_true", help="открыть в браузере, а не в своём окне")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-show", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    from nicegui import app, ui

    from panel.app import setup
    from panel.window import guard_close

    setup()
    common = dict(host="127.0.0.1", port=args.port or free_port(), title="kazcoins sniper",
                  language="ru", reload=False, show_welcome_message=False, favicon="🪙")
    if args.web:
        ui.run(show=not args.no_show, **common)
        return
    app.native.start_args.update(func=guard_close, localization=WORDS)
    app.native.window_args.update(min_size=(720, 600), background_color="#EDF0F2")
    ui.run(native=True, window_size=(1180, 820), **common)


if __name__ in {"__main__", "__mp_main__"}:
    if sys.version_info < (3, 11):
        sys.exit("Пульту нужен Python 3.11 или новее")
    main()
