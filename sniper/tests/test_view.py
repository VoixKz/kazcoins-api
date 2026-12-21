"""Тексты и циферблат пульта, без окна и без Chrome."""

from datetime import datetime, timedelta

import pytest

from kazbot.schedule import ALMATY
from panel import report, view
from panel.settings import Settings
from panel.window import close_question

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=ALMATY)


def state(**kw):
    st = dict(busy=True, stage="waiting", message="", problem="", login=True, captcha=False, start_at=None,
              start_text="", search_until=None, cart_until=None, unsure=False, found=[], added=[], failed=[])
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


@pytest.mark.parametrize("st, asks", [
    (None, None),
    (state(stage="stopped"), None),
    (state(busy=False), None),
    (state(), "поиск остановится"),
    (state(stage="searching", added=[COIN]), "Chrome останется открытым"),
    (state(stage="checkout", unsure=True), "Chrome останется открытым"),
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
    text = report.build(Settings(profile="/Users/aigerim/p"))
    assert "aigerim" not in text.lower()
    assert "~/kazcoins-profile" in text and '"profile": "~/p"' in text
