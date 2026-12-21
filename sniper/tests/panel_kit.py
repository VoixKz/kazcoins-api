"""Пульт отдельным процессом на учебном магазине."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from kazbot.link import LinkClient

PULT = Path(__file__).resolve().parent.parent / "pult.py"


class PanelProc:
    def __init__(self, shop, folder: Path):
        self.home = folder / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        # С переменными pytest NiceGUI включает свой тестовый режим.
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "NICEGUI"))}
        self.env = {**clean, "KAZCOINS_HOME": str(self.home), "KAZCOINS_API": shop.url,
                    "KAZCOINS_SITE": shop.url, "KAZCOINS_EXPORT": str(folder)}
        # Проверочный запуск не должен попасть в настоящий профиль Chrome.
        self.profile = str(folder / "profile")
        self.proc = None

    def start(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/"
        self.out = open(self.home / "pult.log", "a")
        self.proc = subprocess.Popen([sys.executable, str(PULT), "--web", "--no-show", "--port", str(port)],
                                     env=self.env, stdout=self.out, stderr=self.out)
        end = time.time() + 20
        while time.time() < end:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return self
            time.sleep(0.1)
        raise AssertionError((self.home / "pult.log").read_text())

    def stop(self):
        if self.proc:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(10)
            self.proc = None
            self.out.close()

    def close(self):
        self.stop()
        old = os.environ.get("KAZCOINS_HOME")
        os.environ["KAZCOINS_HOME"] = str(self.home)
        try:
            c = LinkClient.find()
            if c:
                os.kill(c.pid, signal.SIGTERM)
        finally:
            os.environ["KAZCOINS_HOME"] = old
