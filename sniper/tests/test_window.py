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


def test_chrome_is_raised_above_other_windows(pw):
    """Галочку «Я не робот» ставит человек, поэтому Chrome бота должен оказаться перед ним."""
    from kazbot import osutil
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND

    def front(hwnd) -> int:
        """Окно, которое человек видит в середине окна Chrome."""
        r = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
        point = wintypes.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        return user32.GetAncestor(user32.WindowFromPoint(point), 2)

    def name(hwnd) -> str:
        text = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(wintypes.HWND(hwnd), text, 200)
        return text.value
    # Окно закрывает собой Chrome и только потом называет себя готовым: пока оно «поверх всех», поднимать рано.
    cover = ("import sys, tkinter as t; r = t.Tk(); r.state('zoomed'); r.attributes('-topmost', True); r.update(); "
             "r.attributes('-topmost', False); r.update(); r.after(300, lambda: r.title(sys.argv[1])); r.mainloop()")
    b, covers = pw.chromium.launch(channel="chrome", headless=False, args=["--no-proxy-server"]), []
    try:
        b.new_page().set_content("<title>KAZCOINS</title>")
        hwnd = until(osutil._browser_windows, 20, "окно Chrome не нашлось")[0]
        for n in range(3):
            covers.append(subprocess.Popen([sys.executable, "-c", cover, f"cover {n}"]))
            until(lambda: name(front(hwnd)) == f"cover {n}", 20, "чужое окно не закрыло Chrome")
            osutil.raise_browser()
            end = time.time() + 5
            while front(hwnd) != hwnd and time.time() < end:
                time.sleep(0.2)
            assert front(hwnd) == hwnd, f"раз {n + 1}: поверх Chrome окно «{name(front(hwnd))}»"
    finally:
        for c in covers:
            c.kill()
        b.close()
