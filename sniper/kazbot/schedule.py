"""Когда начинать поиск."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# Астана = UTC+5, без перехода на летнее время.
ALMATY = timezone(timedelta(hours=5))

WEEKDAYS = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]


def now_almaty() -> datetime:
    return datetime.now(ALMATY)


def parse_at(at: str) -> tuple[int, int]:
    """'10:00' -> (10, 0). ValueError, если это не время."""
    t = datetime.strptime(at.strip(), "%H:%M")
    return t.hour, t.minute


def minutes_between(at: str, until: str) -> int:
    """'10:00', '13:00' -> 180. Ноль или меньше, если конец не позже начала."""
    (h1, m1), (h2, m2) = parse_at(at), parse_at(until)
    return (h2 - h1) * 60 + m2 - m1


def next_start(now: datetime, at: str, max_minutes: int) -> tuple[datetime, str]:
    """
    Возвращает (время старта, "wait" | "now").

    "now": назначенное время сегодня уже прошло, но магазин ещё может работать.
    Суббота и воскресенье пропускаются: магазин работает пн–пт.
    """
    hh, mm = parse_at(at)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now.weekday() < 5:
        if now < target:
            return target, "wait"
        if now - target <= timedelta(minutes=max_minutes):
            return target, "now"
    target += timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    return target, "wait"


def day_time(now: datetime, text) -> datetime | None:
    """'13:00:00' -> сегодня в 13:00. None, если это не время."""
    try:
        hh, mm = parse_at(str(text)[:5])
    except ValueError:
        return None
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def shop_start(now: datetime, hours: dict | None) -> tuple[datetime, str, str]:
    """(время старта, "wait" | "now", пояснение) по часам, которые отдал сайт магазина.
    Своих часов у бота нет: если сайт их не назвал, поиск начинается сразу и ждёт открытия сам."""
    if not hours:
        return now, "now", "Сайт пока не сказал часы работы, проверяю дальше"
    if hours.get("status"):
        ends = day_time(now, hours.get("close_time"))
        return now, "now", "Магазин открыт" + (f" до {ends:%H:%M}" if ends and ends > now else "") + ", начинаю сразу"
    closed = "Магазин сейчас закрыт, начну, как только откроется"
    try:
        at, until = (str(hours.get(k))[:5] for k in ("start_time", "close_time"))
        target, kind = next_start(now, at, max(0, minutes_between(at, until) - 1))
    except ValueError:
        return now, "now", closed
    if kind == "now":
        return target, kind, closed
    return target, kind, f"Магазин откроется {_day(now, target)} в {target:%H:%M}, начну сам"


def describe_start(now: datetime, target: datetime, kind: str) -> str:
    if kind == "now":
        return "Время старта прошло, начинаю сейчас"
    return f"Старт {_day(now, target)} в {target:%H:%M}"


def _day(now: datetime, target: datetime) -> str:
    days = (target.date() - now.date()).days
    if days < 2:
        return "завтра" if days else "сегодня"
    name = WEEKDAYS[target.weekday()]
    return ("во " if name == "вторник" else "в ") + name
