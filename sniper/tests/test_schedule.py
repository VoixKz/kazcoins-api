import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from kazbot import schedule
from kazbot.schedule import (ALMATY, describe_start, from_computer, minutes_between, next_start, now_almaty,
                             shop_start)


def at(day, h, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=ALMATY)


@pytest.mark.parametrize("now, target, kind, text", [
    (at(22, 9), at(22, 10), "wait", "Старт сегодня в 10:00"),
    (at(22, 10), at(22, 10), "now", "Время старта прошло, начинаю сейчас"),
    (at(22, 10, 2), at(22, 10), "now", "Время старта прошло, начинаю сейчас"),
    (at(22, 13, 1), at(23, 10), "wait", "Старт завтра в 10:00"),
    (at(25, 14), at(28, 10), "wait", "Старт в понедельник в 10:00"),
    (at(26, 10, 30), at(28, 10), "wait", "Старт в понедельник в 10:00"),
])
def test_next_start(now, target, kind, text):
    assert next_start(now, "10:00", 180) == (target, kind)
    assert describe_start(now, target, kind) == text


def shop(open, start="10:00:00", close="13:00:00"):
    return {"status": open, "start_time": start, "close_time": close}


@pytest.mark.parametrize("now, hours, target, kind, text", [
    (at(22, 11), shop(True), at(22, 11), "now", "Магазин открыт до 13:00, начинаю сразу"),
    (at(26, 20), shop(True, close="22:00:00"), at(26, 20), "now", "Магазин открыт до 22:00, начинаю сразу"),
    (at(22, 14), shop(True), at(22, 14), "now", "Магазин открыт, начинаю сразу"),
    (at(22, 9), shop(False), at(22, 10), "wait", "Магазин откроется сегодня в 10:00, начну сам"),
    (at(22, 9), shop(False, "09:30:00"), at(22, 9, 30), "wait", "Магазин откроется сегодня в 09:30, начну сам"),
    (at(22, 11), shop(False), at(22, 10), "now", "Магазин сейчас закрыт, начну, как только откроется"),
    (at(22, 13), shop(False), at(23, 10), "wait", "Магазин откроется завтра в 10:00, начну сам"),
    (at(25, 13), shop(False), at(28, 10), "wait", "Магазин откроется в понедельник в 10:00, начну сам"),
    (at(22, 9), None, at(22, 9), "now", "Сайт пока не сказал часы работы, проверяю дальше"),
    (at(22, 9), {"status": False, "start_time": "скоро"}, at(22, 9), "now", "Магазин сейчас закрыт, начну, как только откроется"),
])
def test_start_by_shop_hours(now, hours, target, kind, text):
    assert shop_start(now, hours) == (target, kind, text)


def test_minutes_between():
    assert minutes_between("10:00", "13:00") == 180
    assert minutes_between("10:30", "10:05") == -25


@pytest.mark.parametrize("bad", ["25:00", "10", "", "ab:cd"])
def test_bad_time(bad):
    with pytest.raises(ValueError):
        next_start(at(22, 9), bad, 180)


HOLIDAYS = {"status": False, "start_time": "10:00:00", "close_time": "13:00:00",
            "text": "<p><strong>Уважаемые покупатели!</strong></p><p>Магазин&nbsp;закрыт с 28 декабря.</p>"}


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(schedule, "_shift", timedelta(0))
    return lambda late, slow=0.2: schedule.trust_shop(
        format_datetime(datetime.now(timezone.utc) + timedelta(seconds=late), usegmt=True), time.time() - slow, time.time())


def test_time_comes_from_the_shop(clock):
    """На новом компьютере стоял старый часовой пояс: в 10:02 бот показывал 09:02."""
    clock(3600)
    assert abs((now_almaty() - datetime.now(ALMATY)).total_seconds() - 3600) < 2
    assert abs(schedule.clock_error() - 3600) <= 2
    assert abs((from_computer(time.time()) - now_almaty()).total_seconds()) < 1
    clock(0)
    assert abs(schedule.clock_error()) <= 1


def test_small_or_uncertain_difference_is_ignored(clock):
    clock(1)
    clock(0, slow=12)                               # сайт отвечал 12 секунд, замер неточный
    for bad in (None, "", "вчера"):
        schedule.trust_shop(bad, 0, 0)
    assert schedule.clock_error() == 0


def test_announcement_of_a_closed_shop():
    assert schedule.notice(HOLIDAYS) == "Уважаемые покупатели! Магазин закрыт с 28 декабря."
    assert schedule.notice({**HOLIDAYS, "status": True}) == schedule.notice(None) == ""
    now = datetime(2026, 12, 25, 18, 0, tzinfo=ALMATY)
    assert shop_start(now, HOLIDAYS)[2].startswith("По обычным часам магазин откроется в понедельник в 10:00")
