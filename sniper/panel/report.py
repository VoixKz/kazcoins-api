"""Файл с логом, который можно отправить автору программы."""

from __future__ import annotations

import getpass
import json
import os
import platform
import re
from dataclasses import asdict
from pathlib import Path

from kazbot import VERSION
from kazbot.osutil import home
from kazbot.schedule import now_almaty

from .settings import Settings


def redact(text: str) -> str:
    """Убирает имя пользователя и путь к его папке."""
    folder = str(Path.home())
    # В настройках путь Windows записан с двойными чертами.
    for path in (folder.replace("\\", "\\\\"), folder):
        text = re.sub(re.escape(path), "~", text, flags=re.I)
    for name in {getpass.getuser(), Path.home().name}:      # на Windows они бывают разными
        if len(name) > 2:
            text = re.sub(re.escape(name), "<имя>", text, flags=re.I)
    return text


def _tail(path: Path, lines: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "(пусто)"


def build(s: Settings) -> str:
    logs = sorted((home() / "logs").glob("*.log"))
    parts = [
        f"kazcoins sniper {VERSION}",
        f"{platform.system()} {platform.release()}, Python {platform.python_version()}",
        "Настройки: " + json.dumps(asdict(s), ensure_ascii=False),
        "", "Лог:", _tail(logs[-1], 3000) if logs else "(пусто)",
        "", "Вывод бота:", _tail(home() / "bot-output.log", 200),
        "", "Вывод пульта:", _tail(home() / "pult-output.log", 100),
    ]
    return redact("\n".join(parts))


def export_folder() -> Path:
    custom = os.environ.get("KAZCOINS_EXPORT")
    if custom:
        return Path(custom)
    downloads = Path.home() / "Downloads"
    return downloads if downloads.is_dir() else Path.home()


def save(s: Settings) -> Path:
    path = export_folder() / f"kazcoins-log-{now_almaty():%Y-%m-%d-%H%M%S}.txt"
    path.write_text(build(s), encoding="utf-8")
    return path
