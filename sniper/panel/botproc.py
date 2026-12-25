"""Запуск бота отдельным процессом и разговор с ним."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from kazbot import VERSION
from kazbot.link import LinkClient
from kazbot.osutil import home

from .settings import Settings

SNIPER = Path(__file__).resolve().parent.parent / "sniper.py"
FROZEN = bool(getattr(sys, "frozen", False))    # собрано в один файл программы
START_WAIT_S = 90 if FROZEN else 20             # собранная программа сначала распаковывается
OVER = ("stopped", "finished", "error")
STOP_WAIT_S = 10
STOP_WAIT_ADDING_S = 90      # монета как раз добавляется, даём узнать, чем кончится


class BotError(Exception):
    """Текст показывается человеку."""


class BotProc:
    def __init__(self):
        self._lock = threading.Lock()
        self._client: LinkClient | None = None
        self._seq = 0
        self._stop_at: float | None = None
        self.last: dict | None = None        # последнее известное состояние
        self.log: list[dict] = []

    # ------------------------------------------------------------ состояние

    def poll(self) -> dict | None:
        """Состояние работающего бота или None. Новые строки лога складывает в self.log."""
        if self._client is None:
            self._client = LinkClient.find()
            self._seq = 0
            if self._client is None:
                return None
        st = self._client.state(self._seq)
        if st is None:
            self._client = None
            self._stop_at = None
            if self.last and self.last["stage"] not in OVER:
                self.last = {**self.last, "stage": "error", "busy": False,
                             "message": "Бот неожиданно остановился. Сохраните лог"}
            elif self.last:
                self.last = {**self.last, "busy": False}
            return None
        lines = st.pop("log")
        if lines:
            self._seq = lines[-1]["seq"]
            self.log = (self.log + lines)[-500:]
        self.last = st
        self._force_stop(st)
        return st

    def _force_stop(self, st: dict):
        if self._stop_at is None or st["added"] or st["unsure"] or st["done"] or st["stage"] in OVER:
            return
        wait = STOP_WAIT_ADDING_S if st["stage"] == "adding" else STOP_WAIT_S
        if time.time() - self._stop_at > wait:
            self._stop_at = None
            try:
                os.kill(st["pid"], signal.SIGTERM)
            except OSError:
                pass

    # ------------------------------------------------------------ команды

    def login(self, s: Settings):
        """Открывает в Chrome страницу входа. Сохранённый вход не годится: сайт держит его один час."""
        with self._lock:
            if not self._ensure(s).send("login"):
                raise BotError("Бот не отвечает. Попробуйте ещё раз")

    def start(self, s: Settings):
        with self._lock:
            client = self._ensure(s)
            st = client.state()
            if st and st["busy"]:
                return
            if not client.send("start", s.to_args()):
                raise BotError("Бот не отвечает. Попробуйте ещё раз")

    def stop(self):
        client = self._client or LinkClient.find()
        if client and client.send("stop"):
            self._stop_at = time.time()

    def checkout(self):
        client = self._client or LinkClient.find()
        if client:
            client.send("checkout")

    def go_on(self):
        """Человек оплатил, можно искать дальше."""
        client = self._client or LinkClient.find()
        if client:
            client.send("go_on")

    def _ensure(self, s: Settings) -> LinkClient:
        """Работающий бот с нужным профилем. Второго не запускает."""
        client = LinkClient.find()
        st = client.state() if client else None
        if st and st["stage"] in OVER:
            self._wait_gone(client)
            st = None
        # Бот от прошлой версии программы не поймёт новых настроек.
        if st and not st["busy"] and st["profile"] and \
                (st["profile"], st["channel"], st["version"]) != (s.profile_path(), s.channel, VERSION):
            client.send("stop")
            self._wait_gone(client)
            st = None
        if st:
            self._client = client
            return client
        return self._launch(s)

    @staticmethod
    def _wait_gone(client: LinkClient):
        end = time.time() + 15
        while client.state() is not None:
            if time.time() > end:
                raise BotError("Прошлый запуск ещё не закончился. Подождите немного")
            time.sleep(0.2)

    def _launch(self, s: Settings) -> LinkClient:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        kw = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
              if sys.platform.startswith("win") else {"start_new_session": True})
        program, folder = [sys.executable, str(SNIPER)], SNIPER.parent
        if FROZEN:
            # Бот распаковывает себя отдельно, поэтому переживёт закрытие пульта.
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            program, folder = [sys.executable, "--bot"], home()
        with open(home() / "bot-output.log", "w", encoding="utf-8") as out:
            child = subprocess.Popen(
                [*program, "--serve", f"--profile={s.profile_path()}", f"--channel={s.channel}"],
                stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, cwd=folder, **kw)
        end = time.time() + START_WAIT_S
        while time.time() < end:
            client = LinkClient.find()
            if client:
                threading.Thread(target=child.wait, daemon=True).start()
                self._client, self._seq = client, 0
                return client
            if child.poll() is not None:
                break
            time.sleep(0.1)
        raise BotError("Бот не запустился. Сохраните лог и пришлите его автору программы")
