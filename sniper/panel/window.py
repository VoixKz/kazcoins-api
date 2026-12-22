"""Своё окно программы. Перед закрытием спрашивает, если бот ещё работает."""

from __future__ import annotations

import sys
import threading
import webbrowser

from kazbot.link import LinkClient

OVER = ("stopped", "finished", "error")
WINDOWS = sys.platform.startswith("win")
# В Windows 11 и обновлённой Windows 10 этот компонент уже есть. Без него окно было бы пустым.
WEBVIEW2 = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"


def say(text: str, ask: bool = False) -> bool:
    """Системное сообщение Windows, когда своего окна ещё нет. True, если нажали «Да»."""
    import ctypes
    kind = 0x04 | 0x20 if ask else 0x10                 # Да и Нет с вопросом или ошибка
    return ctypes.windll.user32.MessageBoxW(None, text, "kazcoins sniper", kind | 0x10000) == 6


def has_webview2() -> bool:
    import winreg
    for root, folder in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\"),
                         (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\"), (winreg.HKEY_CURRENT_USER, "SOFTWARE\\")):
        try:
            with winreg.OpenKey(root, folder + WEBVIEW2) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def can_open() -> bool:
    """Есть ли всё для окна. Если нет, говорит, что поставить."""
    if not WINDOWS or has_webview2():
        return True
    if say("Для окна программы нужен бесплатный компонент Microsoft WebView2, на этом компьютере его нет.\n\n"
           "Открыть страницу Microsoft, чтобы скачать его? Нужен «Evergreen Bootstrapper». "
           "После установки откройте программу снова.", ask=True):
        webbrowser.open(WEBVIEW2_PAGE)
    return False


def close_question(st: dict | None) -> str | None:
    """Что спросить перед закрытием. None: можно закрывать молча."""
    if not st or not st["busy"] or st["stage"] in OVER:
        return None
    if st["added"] or st["unsure"] or st["done"]:
        return "Монеты в корзине. Chrome останется открытым, чтобы вы могли оплатить. Закрыть пульт?"
    return "Бот ещё работает. Если закрыть пульт, поиск остановится. Закрыть?"


def after_close(client: LinkClient | None, st: dict | None):
    """Без монет в корзине бот не нужен, с монетами Chrome остаётся открытым."""
    if client and st and not (st["added"] or st["unsure"] or st["done"]):
        client.send("stop")


def guard_close():
    """Выполняется в процессе окна."""
    import webview
    window = webview.windows[0]
    allowed = threading.Event()

    def look():
        client = LinkClient.find()
        return client, client.state() if client else None

    def ask(question: str):
        if window.create_confirmation_dialog("kazcoins sniper", question):
            allowed.set()
            after_close(*look())
            window.destroy()

    def closing():
        if allowed.is_set():
            return True
        client, st = look()
        question = close_question(st)
        if question is None:
            after_close(client, st)
            return True
        # Спрашивать прямо здесь нельзя: окно ждёт ответа и диалог не появится.
        threading.Thread(target=ask, args=(question,), daemon=True).start()
        return False

    window.events.closing += closing
