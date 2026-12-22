"""Своё окно программы. Перед закрытием спрашивает, если бот ещё работает."""

from __future__ import annotations

import threading

from kazbot.link import LinkClient

OVER = ("stopped", "finished", "error")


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
