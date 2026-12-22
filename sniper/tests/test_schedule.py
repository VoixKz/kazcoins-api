from datetime import datetime

import pytest

from kazbot.schedule import ALMATY, describe_start, minutes_between, next_start, shop_start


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
