from datetime import datetime

import pytest

from kazbot.schedule import ALMATY, describe_start, next_start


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


@pytest.mark.parametrize("bad", ["25:00", "10", "", "ab:cd"])
def test_bad_time(bad):
    with pytest.raises(ValueError):
        next_start(at(22, 9), bad, 180)
