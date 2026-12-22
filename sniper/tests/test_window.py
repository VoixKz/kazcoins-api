"""Настоящее окно программы на Windows: открывается, показывает каталог, закрывается без следов."""

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

from panel_kit import EXE, PULT, PanelProc

pytestmark = pytest.mark.skipif(not sys.platform.startswith("win"), reason="окно проверяем на Windows")
TITLE, WM_CLOSE = "kazcoins sniper", 0x0010


def windows() -> list[int]:
    """Видимые окна программы. Заставка и окно выбора называются иначе."""
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        text = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(hwnd, text, 200)
        size = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(size))
        if text.value == TITLE and user32.IsWindowVisible(hwnd) and size.right - size.left > 600:
            found.append(hwnd)
        return True
    user32.EnumWindows(look, 0)
    return found


def until(check, seconds: float, what: str):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.3)
    raise AssertionError(what)


def test_own_window_opens_shows_the_catalogue_and_closes(shop, tmp_path):
    import psutil
    from PIL import ImageGrab
    for i in range(12):
        shop.add_coin(700 + i, "2026-10-22", {"Astana branch": 3}, name=f"MONETA {i}", price=41000)
    p = PanelProc(shop, tmp_path)
    # Как двойной клик: программа не получает чужого вывода и пишет в свой файл.
    program = ["cmd", "/c", "start", "", EXE] if EXE else ["cmd", "/c", str(PULT.with_name("START.bat"))]
    before = {x.pid for x in psutil.process_iter()}
    subprocess.Popen(program, env=p.env, stdin=subprocess.DEVNULL)
    log = p.home / "pult-output.log"
    try:
        hwnd = until(windows, 120, "окно не открылось")[0]
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        box, screen = wintypes.RECT(), wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(box))
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(screen), 0)
        sides = [(r.left, r.top, r.right, r.bottom) for r in (box, screen)]
        assert box.left >= screen.left and box.top >= screen.top and \
            box.right <= screen.right and box.bottom <= screen.bottom, f"окно не помещается на экран: {sides}"
        turquoise = (0, 104, 122)

        def painted():
            shot = ImageGrab.grab()
            folder = Path(os.environ.get("KAZCOINS_SHOTS", tmp_path))
            folder.mkdir(exist_ok=True)
            shot.save(folder / f"window-{'exe' if EXE else 'start-bat'}.png")
            return sum(1 for c in shot.convert("RGB").resize((512, 384), 0).getdata() if c == turquoise) > 500
        until(painted, 60, "окно открылось, но пустое")
        time.sleep(3)
        painted()
        ours = [x for x in psutil.process_iter() if x.pid not in before and
                x.name().lower() in ("kazcoins-sniper.exe", "pythonw.exe")]
        assert ours
        assert "Traceback" not in log.read_text(encoding="utf-8"), log.read_text(encoding="utf-8")
        ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        until(lambda: not [x for x in ours if x.is_running()], 30, "окно закрыли, а программа осталась")
    except AssertionError as e:
        raise AssertionError(f"{e}\n{log.read_text(encoding='utf-8') if log.exists() else 'лога нет'}") from None
    finally:
        for x in psutil.process_iter():
            if x.pid not in before and x.name().lower() in ("kazcoins-sniper.exe", "pythonw.exe"):
                x.kill()
