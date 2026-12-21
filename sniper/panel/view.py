"""Что написать на экране по состоянию бота. Без NiceGUI, чтобы проверять отдельно."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from kazbot.schedule import describe_start, next_start, now_almaty

from .settings import Settings

REEDS = 60


@dataclass
class Dial:
    """Монета-циферблат: крупный текст, подпись, сколько насечек горит, вид."""
    text: str
    caption: str
    lit: int
    kind: str = "idle"          # idle | wait | search | cart


TITLES = {
    "opening": "Открываю Chrome",
    "login": "Нужен вход",
    "ready": "Вход выполнен",
    "waiting": "Жду старта",
    "searching": "Ищу монеты",
    "adding": "Кладу монету в корзину",
    "finished": "Поиск закончен",
    "stopped": "Остановлено",
    "error": "Не получилось",
}


def clock(seconds: float) -> str:
    n = max(0, math.ceil(seconds))
    h, m, s = n // 3600, n // 60 % 60, n % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def _left(st: dict, key: str, now: datetime) -> float | None:
    raw = st.get(key)
    return (datetime.fromisoformat(raw) - now).total_seconds() if raw else None


def has_cart(st: dict | None) -> bool:
    return bool(st and (st["added"] or st["unsure"]))


def search_began(st: dict | None, now: datetime | None = None) -> bool:
    if not st or not st["busy"]:
        return False
    start = _left(st, "start_at", now or now_almaty())
    return start is not None and start <= 0


def dial(st: dict | None, now: datetime | None = None) -> Dial:
    now = now or now_almaty()
    if st:
        pay = _left(st, "cart_until", now)
        if has_cart(st) and pay is not None and st["stage"] not in ("finished", "stopped"):
            if pay <= 0:
                return Dial("00:00", "время резерва вышло", 0, "cart")
            return Dial(clock(pay), "примерно осталось на оплату",
                        max(1, min(REEDS, math.ceil(pay / 900 * REEDS))), "cart")
        if st["busy"]:
            start = _left(st, "start_at", now)
            if start and start > 0:
                lit = math.ceil(start if start <= 60 else start / 60)
                return Dial(clock(start), "до старта", min(REEDS, lit), "wait")
            if st["stage"] in ("searching", "adding", "login"):
                return Dial(f"{now:%H:%M}", "идёт поиск", REEDS, "search")
    return Dial(f"{now:%H:%M}", "время в Астане", now.minute, "idle")


def headline(st: dict | None, now: datetime | None = None) -> tuple[str, str]:
    """(заголовок, пояснение)."""
    now = now or now_almaty()
    if not st:
        return "Бот не запущен", "Проверьте настройки и нажмите «Запустить». Войти можно заранее."
    if st["captcha"]:
        return "Нужна ваша помощь", "Поставьте галочку «Я не робот» в окне Chrome"
    stage = st["stage"]
    text = st["message"]
    if stage == "checkout":
        title = "Монеты в корзине" if st["added"] else "Проверьте корзину"
        return title, text + ". Когда закончите, закройте Chrome"
    title = TITLES.get(stage, "")
    if stage == "login" and st["busy"] and not (_left(st, "start_at", now) or 0) > 0:
        title = "Нужен вход, иначе монеты не добавить"
    if stage == "waiting":
        title = st["start_text"] or title
        text = text or "Chrome не закрывайте. Компьютер сам не уснёт, но крышку ноутбука не опускайте"
    if stage == "ready":
        text = text or "Можно запускать"
    more = _left(st, "search_until", now)
    if stage in ("searching", "adding") and more is not None and has_cart(st):
        text = f"Остальные монеты ищу ещё {clock(more)}"
    return title, "" if text.strip(".") == title else text


def planned_start(s: Settings, now: datetime | None = None) -> str:
    """Когда начнётся поиск, если нажать «Запустить» сейчас."""
    now = now or now_almaty()
    if s.no_wait:
        return "Начну сразу"
    try:
        target, kind = next_start(now, s.at or "", s.max_minutes)
    except (ValueError, TypeError):
        return ""
    return "Время старта прошло, начну сразу" if kind == "now" else describe_start(now, target, kind)


def money(value) -> str:
    return f"{value:,}".replace(",", "\u00a0") + "\u00a0₸" if isinstance(value, int) else ""


def day(value) -> str:
    try:
        return f"{datetime.strptime(str(value)[:10], '%Y-%m-%d'):%d.%m.%Y}"
    except ValueError:
        return ""
