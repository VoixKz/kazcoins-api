"""Тексты и циферблат пульта, без окна и без Chrome."""

import json
from datetime import datetime, timedelta

import pytest

from kazbot import plan
from kazbot.schedule import ALMATY
from panel import report, view
from panel.settings import Settings
from panel.window import close_question

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=ALMATY)


def state(**kw):
    st = dict(busy=True, stage="waiting", message="", problem="", login=True, captcha=False, start_at=None,
              start_text="", search_until=None, cart_until=None, unsure=False, found=[], added=[], failed=[], left=[],
              done=[], can_go_on=False, until=None)
    return {**st, **kw}


def at(**kw):
    return (NOW + timedelta(**kw)).isoformat()


COIN = {"id": 1, "name": "X", "qty": 1, "branch": "Astana"}


@pytest.mark.parametrize("st, text, kind", [
    (None, "09:00", "idle"),
    (state(start_at=at(hours=1)), "1:00:00", "wait"),
    (state(start_at=at(seconds=42)), "00:42", "wait"),
    (state(stage="searching", start_at=at(minutes=-1)), "09:00", "search"),
    (state(stage="searching", start_at=at(minutes=-1), added=[COIN], cart_until=at(minutes=14)), "14:00", "cart"),
    (state(stage="checkout", added=[COIN], cart_until=at(minutes=-1)), "00:00", "cart"),
    (state(stage="stopped", busy=False), "09:00", "idle"),
])
def test_dial(st, text, kind):
    d = view.dial(st, NOW)
    assert (d.text, d.kind) == (text, kind)
    assert 0 <= d.lit <= view.REEDS


def test_captcha_beats_every_other_headline():
    title, text = view.headline(state(stage="adding", captcha=True), NOW)
    assert title == "Нужна ваша помощь" and "Я не робот" in text


def test_headline_never_repeats_itself():
    assert view.headline(state(stage="stopped", busy=False, message="Остановлено"), NOW) == ("Остановлено", "")


def test_unanswered_add_asks_to_check_the_cart():
    assert view.headline(state(stage="checkout", unsure=True, message="Посмотрите в Chrome"), NOW)[0] == "Проверьте корзину"


def test_working_hours_are_said_in_words():
    till = at(hours=4)
    text = lambda **kw: view.headline(state(until=till, **kw), NOW)
    assert "до 13:00" in text(stage="searching")[1]
    title, more = text(stage="checkout", added=[COIN], message="Оплатите заказ в окне Chrome", can_go_on=True)
    assert title == "Монеты в корзине" and "не закрывайте" in more and "до 13:00" in more
    assert text(stage="checkout", added=[COIN], message="Оплатите")[1] == "Оплатите. Когда закончите, закройте Chrome"
    assert text(stage="searching", done=[COIN])[1].startswith("Ищу дальше до 13:00")
    assert text(stage="checkout", done=[COIN], message="Поиск закончен") == \
        ("Поиск закончен", "Когда закончите, закройте Chrome")


@pytest.mark.parametrize("now, kw, text", [
    (dict(hours=0), {}, "Старт сегодня в 10:00"),
    (dict(hours=2), {}, "Время уже идёт, начну сразу"),
    (dict(hours=4, minutes=30), {}, "Старт завтра в 10:00"),
    (dict(hours=4, minutes=30), dict(until="14:00"), "Время уже идёт, начну сразу"),
    (dict(hours=0), dict(until="09:00"), ""), (dict(hours=0), dict(until=None), ""),
])
def test_planned_start(now, kw, text):
    assert view.planned_start(Settings(hours="own", **kw), NOW + timedelta(**now)) == text


def test_planned_start_by_shop_hours():
    hours = {"status": True, "start_time": "10:00:00", "close_time": "13:00:00"}
    assert view.planned_start(Settings(), NOW, hours) == "Магазин открыт до 13:00, начинаю сразу"
    assert view.planned_start(Settings(), NOW, {**hours, "status": False}) == "Старт сегодня в 10:00"
    assert "на сайте" in view.planned_start(Settings(), NOW)


@pytest.mark.parametrize("st, asks", [
    (None, None),
    (state(stage="stopped"), None),
    (state(busy=False), None),
    (state(), "поиск остановится"),
    (state(stage="searching", added=[COIN]), "Chrome останется открытым"),
    (state(stage="checkout", unsure=True), "Chrome останется открытым"),
    (state(stage="searching", done=[COIN]), "Chrome останется открытым"),
])
def test_close_question(st, asks):
    q = close_question(st)
    assert q is None if asks is None else asks in q


def test_saved_log_hides_the_user(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZCOINS_HOME", str(tmp_path))
    monkeypatch.setattr(report.getpass, "getuser", lambda: "aigerim")
    monkeypatch.setattr(report.Path, "home", lambda: report.Path("/Users/aigerim"))
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "2026-12-22.log").write_text("профиль: /Users/aigerim/kazcoins-profile\nAigerim\n", encoding="utf-8")
    if report.os.name == "nt":
        monkeypatch.setattr(report, "redact", lambda t, real=report.redact: real(t.replace("/Users/aigerim", str(report.Path.home()))))
    text = report.build(Settings(profile="/Users/aigerim/p"))
    assert "aigerim" not in text.lower()
    assert "~/kazcoins-profile" in text and '"profile": "~/p"' in text


def test_saved_log_hides_a_windows_folder(monkeypatch):
    """Папка может называться не так, как пользователь, а в настройках черты в пути двойные."""
    class Home:
        name = "aiger"
        def __str__(self):
            return "C:\\Users\\aiger"
    monkeypatch.setattr(report.Path, "home", Home)
    monkeypatch.setattr(report.getpass, "getuser", lambda: "Aigerim K")
    raw = json.dumps({"profile": "C:\\Users\\aiger\\p"}) + " c:\\users\\aiger\\kazcoins-profile Aigerim K"
    text = report.redact(raw)
    assert "aiger" not in text.lower() and "Users" not in text
    assert text.count("~") == 2


def test_cart_total_warns_about_several_orders():
    a = {**COIN, "qty": 2, "price": 300, "branches": ["Astana"]}
    b = {**COIN, "qty": 1, "price": 1000, "branches": ["Oral", "Astana"]}
    assert view.cart_total(state(added=[a])) == ("Всего 2 шт. на 600\u00a0₸", "")
    total, orders = view.cart_total(state(added=[a, b], branch="Astana"))
    assert total == "Всего 3 шт. на 1\u00a0600\u00a0₸"
    assert orders.startswith("Филиалов: 2") and "Начните с «Astana»" in orders
    assert view.cart_total(state(unsure=True)) == ("", "")


def test_plan_total():
    coins = [{"id": 1, "price": 1000, "quantity": 9}]
    s = Settings(branch_mode="many", qty="max")
    p = plan.make(coins, "new", 5, True, "many", limits={1: 5}, stock={1: {"Astana": 3, "Oral": 9 - 7}})
    assert view.plan_total(p, s) == ("Всего 5 шт. примерно на 5\u00a0000\u00a0₸. "
                                     "Филиал: Astana, недостающее: Oral", view.LIMITS_NOTE)
    p = plan.make(coins, "new", 5, True, "many", limits={1: 5})
    assert "не сказал" in view.plan_total(p, s)[1]
    assert view.plan_total(plan.Plan(), s) == ("", "")
