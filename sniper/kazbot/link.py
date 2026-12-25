"""Состояние бота и связь с пультом: HTTP только на 127.0.0.1, с одноразовым ключом."""

from __future__ import annotations

import hmac
import json
import os
import queue
import secrets
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import VERSION
from .osutil import home
from .schedule import now_almaty

LOG_KEEP = 500


class BotState:
    """Снимок того, что делает бот. Пишет поток бота, читает поток связи."""

    def __init__(self):
        self._lock = threading.Lock()
        self._seq = 0
        self._log: list[dict] = []
        self._data = {"version": VERSION, "pid": os.getpid(), "busy": False,
                      "profile": "", "channel": "", "login": None, "login_until": None,
                      "clock": 0,           # на сколько секунд отстают часы компьютера
                      "notice": "",         # объявление закрытого магазина
                      "limits": {}}         # {номер: лимит}, что показал сайт после входа
        self.reset()

    def reset(self):
        self.update(stage="opening", message="", problem="", captcha=False,
                    start_at=None, start_text="", search_until=None, cart_until=None,
                    branch=None, unsure=False, found=[], added=[], failed=[], left=[],
                    done=[], can_go_on=False, until=None, timer_until=None, timer_min=0)

    def update(self, **kw):
        with self._lock:
            self._data.update(kw)

    def get(self, key):
        with self._lock:
            return self._data.get(key)

    def log(self, text: str):
        with self._lock:
            self._seq += 1
            self._log.append({"seq": self._seq, "time": f"{now_almaty():%H:%M:%S}", "text": text})
            del self._log[:-LOG_KEEP]

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            return json.loads(json.dumps(
                {**self._data, "log": [x for x in self._log if x["seq"] > since]}))


def _file():
    return home() / "bot.json"


class LinkServer:
    def __init__(self, state: BotState, commands: queue.Queue):
        self.key = secrets.token_urlsafe(24)
        key = self.key

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, body, code=200):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _allowed(self) -> bool:
                if hmac.compare_digest(self.headers.get("X-Key") or "", key):
                    return True
                self._reply({"error": "нет доступа"}, 403)
                return False

            def do_GET(self):
                if self._allowed():
                    q = parse_qs(urlsplit(self.path).query)
                    self._reply(state.snapshot(int((q.get("since") or ["0"])[0])))

            def do_POST(self):
                if self._allowed():
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                    if body.get("cmd") == "start":
                        state.update(busy=True)      # пульт сразу видит, что запуск принят
                    commands.put((body.get("cmd"), body.get("args") or []))
                    self._reply({"ok": True})

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        path = _file()
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"port": self._srv.server_port, "key": key, "pid": os.getpid()}, f)

    def close(self):
        self._srv.shutdown()
        self._srv.server_close()
        client = LinkClient.read()
        if client and client.key == self.key:
            _file().unlink(missing_ok=True)


class LinkClient:
    # Мимо системного прокси: связь только внутри компьютера.
    _open = staticmethod(urllib.request.build_opener(urllib.request.ProxyHandler({})).open)

    def __init__(self, port: int, key: str, pid: int):
        self.port, self.key, self.pid = port, key, pid

    @classmethod
    def read(cls) -> "LinkClient | None":
        try:
            d = json.loads(_file().read_text())
            return cls(int(d["port"]), str(d["key"]), int(d["pid"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @classmethod
    def find(cls) -> "LinkClient | None":
        """Клиент работающего бота. None, если бот не запущен."""
        c = cls.read()
        return c if c and c.state() is not None else None

    def _call(self, path: str, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", headers={"X-Key": self.key},
            data=None if body is None else json.dumps(body).encode())
        with self._open(req, timeout=2) as r:
            return json.loads(r.read())

    def state(self, since: int = 0) -> dict | None:
        try:
            return self._call(f"/state?since={since}")
        except (OSError, ValueError):
            return None

    def send(self, cmd: str, args: list[str] | None = None) -> bool:
        try:
            self._call("/cmd", {"cmd": cmd, "args": args or []})
            return True
        except (OSError, ValueError):
            return False
