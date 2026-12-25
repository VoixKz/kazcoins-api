"""Тексты и циферблат пульта, без окна и без Chrome."""

import json
from datetime import datetime, timedelta

import pytest

from kazbot import plan
from kazbot.schedule import ALMATY
from panel import report, view
from panel.settings import Settings
from panel.window import close_question, place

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
    (state(stage="adding", start_at=at(hours=9)), "09:00", "search"),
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


OPEN = {"status": True, "start_time": "10:00:00", "close_time": "13:00:00"}
CLOSED = {**OPEN, "status": False}


@pytest.mark.parametrize("hours, timer, text", [
    (OPEN, 0, "Магазин открыт до 13:00, начинаю сразу"),
    (CLOSED, 0, "Магазин откроется сегодня в 10:00, начну сам"),
    (None, 0, "Часы работы узнаю на сайте магазина"),
    (OPEN, 15, "Магазин открыт до 13:00, начинаю сразу. Таймер остановит бота в 09:15"),
    (CLOSED, 75, "Магазин откроется сегодня в 10:00, начну сам. Таймер остановит бота в 10:15"),
    (CLOSED, 15, "Магазин откроется сегодня в 10:00, начну сам. Но таймер закончится раньше, в 09:15. "
                 "Увеличьте его в «Дополнительно»"),
    (OPEN, -5, "Магазин открыт до 13:00, начинаю сразу"),
])
def test_planned_start(hours, timer, text):
    assert view.planned_start(Settings(timer=timer), NOW, hours) == text


def test_timer_on_the_dial_from_launch_to_the_cart():
    """Запустили заранее: таймер идёт и до открытия, и во время поиска. С корзиной важнее оплата."""
    timer = dict(timer_until=at(minutes=14, seconds=32), timer_min=15)
    d = view.dial(state(start_at=at(minutes=5), **timer), NOW)
    assert (d.text, d.caption, d.kind) == ("14:32", "осталось по таймеру", "wait") and 50 < d.lit < 60
    assert "До открытия 05:00" in view.headline(state(start_at=at(minutes=5), **timer), NOW)[1]
    st = state(stage="searching", start_at=at(minutes=-1), until=at(hours=4), **timer)
    assert (view.dial(st, NOW).text, view.dial(st, NOW).kind) == ("14:32", "search")
    assert "Работаю до 09:14" in view.headline(st, NOW)[1]
    assert view.dial({**st, "added": [COIN], "cart_until": at(minutes=9)}, NOW).text == "09:00"


def test_login_without_launch_says_what_to_press():
    st = state(stage="login", busy=False, login=False, message="Войдите через ЭЦП в окне Chrome")
    assert "Потом нажмите «Запустить»" in view.headline(st, NOW)[1]
    assert "нажмите «Запустить»" in view.headline(state(stage="ready", busy=False), NOW)[1].lower().replace("«запустить»", "«Запустить»")


def test_picked_total():
    coins = [{"id": 1, "price": 1000}, {"id": 2, "price": 500}]
    assert view.picks_total(Settings(), coins) == ""
    assert view.picks_total(Settings(picks={"1": 2, "2": 1, "9": 1}), coins) == \
        "Отмечено монет: 3, всего 4 шт. на 2\u00a0500\u00a0₸"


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
    assert orders.startswith("Филиалов: 2") and "Начните с «Астана»" in orders
    assert view.cart_total(state(unsure=True)) == ("", "")


def test_plan_total():
    coins = [{"id": 1, "price": 1000, "quantity": 9}]
    s = Settings(branch_mode="many", qty="max")
    p = plan.make(coins, "new", 5, True, "many", limits={1: 5}, stock={1: {"Astana": 3, "Oral": 9 - 7}})
    assert view.plan_total(p, s) == ("Всего 5 шт. примерно на 5\u00a0000\u00a0₸. "
                                     "Филиал: Астана, недостающее: Oral", view.LIMITS_NOTE)
    p = plan.make(coins, "new", 5, True, "many", limits={1: 5})
    assert "не сказал" in view.plan_total(p, s)[1]
    assert view.plan_total(plan.Plan(), s) == ("", "")


@pytest.mark.parametrize("area, dpi, size, at", [
    ((0, 0, 1920, 1040), 96, (1180, 820), (370, 110)),
    ((0, 0, 1366, 728), 96, (1180, 712), (93, 8)),
    ((0, 0, 1366, 720), 120, (1076, 560), (8, 8)),              # ноутбук с масштабом 125%
    ((0, 0, 1024, 720), 96, (1008, 704), (8, 8)),
    ((60, 0, 1920, 1080), 96, (1180, 820), (400, 130)),         # панель задач слева
])
def test_window_fits_the_screen(area, dpi, size, at):
    p = place(area, dpi)
    assert ((p["width"], p["height"]), (p["x"], p["y"])) == (size, at)
    assert p["min_size"][0] <= size[0] and p["min_size"][1] <= size[1]


def test_login_text():
    assert view.login_text(None) == ("Вход не проверен", None)
    assert view.login_text(state(login=False)) == ("Нет входа", False)
    assert view.login_text(state(login_until=at(minutes=47))) == ("Вход выполнен, действует до 09:47", True)


def test_trouble_with_login_is_not_a_silent_site():
    from kazbot import hunt, shop_page
    for fine in ("", hunt.LOGIN_TEXT, "Вход истёк. " + hunt.LOGIN_TEXT, hunt.CLEANED, "Сайт отвечает медленно, жду ответа"):
        assert view.site_answers(fine)
    assert not view.site_answers(shop_page.PAGE_FAILED) and not view.site_answers("Сайт магазина не отвечает")


def test_login_that_ends_before_the_opening():
    st = state(start_at=at(hours=1), login_until=at(minutes=40))
    assert view.login_ends_early(st, NOW) == ("Сайт держит вход один час, этот закончится в 09:40. Войдите заново "
                                              "минут за десять до открытия, в 09:50")
    closed = {"status": False, "start_time": "10:00:00", "close_time": "13:00:00"}
    assert "09:40" in view.login_ends_early(state(busy=False, stage="ready", login_until=at(minutes=40)), NOW, closed)
    for fine in (None, state(login=False), state(start_at=at(minutes=5), login_until=at(minutes=50)),
                 state(stage="searching", start_at=at(minutes=-1), login_until=at(minutes=5))):
        assert view.login_ends_early(fine, NOW) == ""


@pytest.mark.parametrize("late, words", [(3600, "отстают на 1 ч."), (-5400, "спешат на 1 ч 30 мин."), (20, "")])
def test_clock_text(late, words):
    text = view.clock_text(late, windows=True)
    assert words in text and bool(text) == bool(words)
    assert not text or "(UTC+05:00) Астана" in text


def test_announcement():
    hours = {"status": False, "text": "<b>Закрыто до 6 января</b>"}
    assert view.announcement(None, hours) == "Объявление магазина: Закрыто до 6 января"
    assert view.announcement(state(notice="Каникулы"), hours) == "Объявление магазина: Каникулы"
    assert view.announcement(None, {"status": True, "text": "x"}) == ""
