"""Лог, уведомления, сон компьютера, поиск браузера, папка данных."""

from __future__ import annotations

import base64
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from .schedule import now_almaty

QUIET = bool(os.environ.get("KAZCOINS_QUIET"))
_sinks: list[Callable[[str], None]] = []


def home() -> Path:
    """Папка с настройками, логами и файлом связи."""
    p = Path(os.environ.get("KAZCOINS_HOME") or Path.home() / ".kazcoins-sniper")
    p.mkdir(parents=True, exist_ok=True)
    return p


def add_log_sink(fn: Callable[[str], None]):
    _sinks.append(fn)


def log(*parts):
    """Строка лога. Закрытый вывод (пульт упал, окно закрыто) не должен ронять бота."""
    text = " ".join(str(p) for p in parts)
    try:
        print(f"[{now_almaty():%H:%M:%S}] {text}", flush=True)
    except (OSError, ValueError):
        pass
    for fn in list(_sinks):
        try:
            fn(text)
        except Exception:
            pass


def open_log_file() -> Path:
    """Пишет лог в файл за сегодня, удаляет логи старше 14 дней."""
    folder = home() / "logs"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.log"):
        if time.time() - old.stat().st_mtime > 14 * 86400:
            old.unlink(missing_ok=True)
    path = folder / f"{now_almaty():%Y-%m-%d}.log"

    def write(text: str):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{now_almaty():%H:%M:%S}] {text}\n")

    add_log_sink(write)
    return path


# ------------------------------------------------------------ уведомления

def _mac_script(title: str, message: str) -> str:
    def q(s: str) -> str:
        return s.replace("\\", " ").replace('"', "'")
    return f'display notification "{q(message)}" with title "{q(title)}" sound name "Glass"'


def _win_script(title: str, message: str) -> str:
    """Названия монет приходят с сайта, поэтому только одинарные кавычки: в них ничего не выполняется."""
    def q(s: str) -> str:
        for ch in "'\u2018\u2019\u201a\u201b":
            s = s.replace(ch, "''")
        return "'" + s + "'"
    ns = "Windows.UI.Notifications"
    return (
        f"[{ns}.ToastNotificationManager, {ns}, ContentType = WindowsRuntime] | Out-Null;"
        f"$t=[{ns}.ToastNotificationManager]::GetTemplateContent([{ns}.ToastTemplateType]::ToastText02);"
        "$x=$t.GetElementsByTagName('text');"
        f"$x.Item(0).AppendChild($t.CreateTextNode({q(title)})) | Out-Null;"
        f"$x.Item(1).AppendChild($t.CreateTextNode({q(message)})) | Out-Null;"
        f"[{ns}.ToastNotificationManager]::CreateToastNotifier('kazcoins')"
        f".Show([{ns}.ToastNotification]::new($t))"
    )


def notify(title: str, message: str):
    """Уведомление ОС со звуком. Никогда не бросает исключений."""
    log("УВЕДОМЛЕНИЕ:", title, "-", message)
    if QUIET:
        return
    try:
        if sys.platform == "darwin":
            cmd = ["osascript", "-e", _mac_script(title, message)]
        elif sys.platform.startswith("win"):
            import winsound
            winsound.MessageBeep(0x30)           # слышно, даже если уведомления Windows выключены
            code = base64.b64encode(_win_script(title, message).encode("utf-16-le")).decode()
            cmd = ["powershell", "-NoProfile", "-EncodedCommand", code]
        else:
            return
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


# ------------------------------------------------------------ окно Chrome

def raise_browser():
    """Поднимает окно Chrome, которое открыл бот, над остальными. Нужно только на Windows:
    там Chrome, запущенный программой, сам лишь мигает на панели задач."""
    if not sys.platform.startswith("win"):
        return
    try:
        for hwnd in _browser_windows():
            _lift(hwnd)
    except Exception as e:
        log("не удалось поднять окно Chrome:", type(e).__name__, e)


def _browser_windows() -> list[int]:
    """Видимые окна Chrome или Edge, которые запустил этот процесс."""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t),
                    ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG),
                    ("flags", w.DWORD), ("exe", w.WCHAR * 260)]
    kernel, user = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    for fn in (kernel.Process32FirstW, kernel.Process32NextW):
        fn.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    parents, entry = {}, Entry()
    entry.size = ctypes.sizeof(Entry)
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    more = kernel.Process32FirstW(snap, ctypes.byref(entry))
    while more:
        parents[entry.pid] = entry.parent
        more = kernel.Process32NextW(snap, ctypes.byref(entry))
    kernel.CloseHandle(snap)

    def ours(pid: int) -> bool:
        for _ in range(8):
            if pid == os.getpid():
                return True
            pid = parents.get(pid, 0)
        return False

    out: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def look(hwnd, _):
        kind, pid = ctypes.create_unicode_buffer(64), w.DWORD()
        user.GetClassNameW(w.HWND(hwnd), kind, 64)
        user.GetWindowThreadProcessId(w.HWND(hwnd), ctypes.byref(pid))
        if user.IsWindowVisible(w.HWND(hwnd)) and kind.value == "Chrome_WidgetWin_1" \
                and user.GetWindowTextLengthW(w.HWND(hwnd)) and ours(pid.value):
            out.append(hwnd)
        return True
    user.EnumWindows(look, 0)
    return out


def _lift(hwnd: int):
    """Поверх остальных окно можно поднять всегда, а передать ему клавиатуру Windows может и не дать."""
    import ctypes
    from ctypes import wintypes as w
    user, h = ctypes.WinDLL("user32"), w.HWND(hwnd)
    if user.IsIconic(h):
        user.ShowWindow(h, 9)
    for place in (-1, -2):                   # над всеми окнами и сразу обратно в обычные
        user.SetWindowPos(h, w.HWND(place), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
    user.SetForegroundWindow(h)


# ------------------------------------------------------------ сон

class KeepAwake:
    """Пока включено, компьютер не засыпает сам. Закрытую крышку ноутбука не отменяет."""

    def __init__(self):
        self._proc = None

    def on(self):
        try:
            if sys.platform == "darwin" and self._proc is None:
                self._proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            elif sys.platform.startswith("win"):
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        except Exception as e:
            log("не удалось запретить сон компьютера:", e)

    def off(self):
        try:
            if self._proc is not None:
                self._proc.terminate()
                self._proc = None
            elif sys.platform.startswith("win"):
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass


# ------------------------------------------------------------ браузер

def dead_proxy() -> str:
    """Адрес автопрокси из настроек Mac, если он не отвечает (так бывает после VPN). Иначе пусто.

    С таким прокси Chrome не открывает ни одного сайта, хотя интернет есть.
    """
    if sys.platform != "darwin":
        return ""
    try:
        text = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=3).stdout
        if "ProxyAutoConfigEnable : 1" not in text:
            return ""
        url = urlsplit(text.split("ProxyAutoConfigURLString : ", 1)[1].split()[0])
        port = url.port or (443 if url.scheme == "https" else 80)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return ""
    if not url.hostname:
        return ""
    try:
        socket.create_connection((url.hostname, port), 2).close()
        return ""
    except OSError:
        return f"{url.hostname}:{port}"


def find_browser(channel: str = "chrome") -> str | None:
    """Путь к установленному Chrome или Edge."""
    edge = channel == "msedge"
    if sys.platform == "darwin":
        app = "Microsoft Edge" if edge else "Google Chrome"
        paths = [Path(root) / f"{app}.app/Contents/MacOS/{app}"
                 for root in ("/Applications", Path.home() / "Applications")]
    elif sys.platform.startswith("win"):
        tail = r"Microsoft\Edge\Application\msedge.exe" if edge else r"Google\Chrome\Application\chrome.exe"
        paths = [Path(os.environ[v]) / tail
                 for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(v)]
    else:
        found = shutil.which("microsoft-edge" if edge else "google-chrome")
        paths = [Path(found)] if found else []
    return next((str(p) for p in paths if p.exists()), None)


def default_profile() -> str:
    """Отдельный профиль: основным профилем Chrome с версии 136 управлять нельзя."""
    return str(Path.home() / "kazcoins-profile")


def system_profile() -> str | None:
    if sys.platform.startswith("win"):
        return os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Google/Chrome")
    return None
