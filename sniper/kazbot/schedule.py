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


def describe_start(now: datetime, target: datetime, kind: str) -> str:
    if kind == "now":
        return "Время старта прошло, начинаю сейчас"
    days = (target.date() - now.date()).days
    if days == 0:
        day = "сегодня"
    elif days == 1:
        day = "завтра"
    else:
        name = WEEKDAYS[target.weekday()]
        day = ("во " if name == "вторник" else "в ") + name
    return f"Старт {day} в {target:%H:%M}"
