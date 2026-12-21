"""Пульт целиком: окно, бот и учебный магазин."""

import json

import pytest
from playwright.sync_api import expect

from panel_kit import PanelProc


@pytest.fixture
def panel(shop, tmp_path):
    shop.auto_login = True
    p = PanelProc(shop, tmp_path)
    (p.home / "settings.json").write_text(json.dumps({"last": {"profile": p.profile, "no_wait": True, "top": 2}}))
    yield p
    p.close()


@pytest.fixture
def page(pw):
    b = pw.chromium.launch(channel="chrome", headless=True, args=["--no-proxy-server"])
    pg = b.new_page()
    pg.set_default_timeout(20000)
    yield pg
    b.close()


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def test_launch_to_cart_and_reopen(shop, panel, page):
    shop.add_coin(901, "2026-10-01", ["Astana branch"], name="ALPHA")
    shop.add_coin(902, "2026-09-01", ["Astana branch"], name="BETA")
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("ALPHA")).to_be_visible(timeout=10000)
    button(page, "Запустить").click()
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=30000)
    assert sorted(c["coin"] for c in shop.cart) == [901, 902]
    expect(page.get_by_text("Вход выполнен", exact=True)).to_be_visible()
    expect(page.get_by_text("примерно осталось на оплату")).to_be_visible()
    expect(button(page, "Показать корзину")).to_be_enabled()
    expect(page.get_by_label("Разных монет")).to_be_disabled()

    # Пульт упал и открыт заново: бот жив, корзина и таймер на месте.
    panel.stop()
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=10000)
    expect(page.get_by_text("ALPHA, 1 шт., Astana branch")).to_be_visible()
    expect(page.get_by_text("примерно осталось на оплату")).to_be_visible()
    assert len(shop.cart) == 2


def test_checkout_before_search_ends(shop, panel, page):
    shop.add_coin(901, "2026-10-01", ["Astana branch"], name="ALPHA")
    panel.start()
    page.goto(panel.url)
    button(page, "Запустить").click()
    button(page, "Перейти к оплате").click(timeout=30000)
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=15000)
    assert [c["coin"] for c in shop.cart] == [901]


def test_wrong_field_blocks_launch_and_is_kept_out_of_the_bot(shop, panel, page):
    panel.start()
    page.goto(panel.url)
    page.get_by_label("Разных монет").fill("0")
    button(page, "Запустить").click()
    expect(page.get_by_text("От 1 до 50")).to_be_visible()
    page.wait_for_timeout(3000)              # боту хватило бы этого времени, чтобы запуститься
    expect(page.get_by_text("Бот не запущен")).to_be_visible()
    assert not (panel.home / "bot.json").exists()


def test_settings_presets_and_rehearsal(shop, panel, page):
    shop.add_coin(901, "2026-10-01", ["Astana branch"], name="ALPHA")
    shop.add_coin(902, "2026-09-01", ["Astana branch"], name="BETA", quantity=0)
    panel.start()
    page.goto(panel.url)
    page.get_by_label("Разных монет").fill("7")
    button(page, "Сохранить как…").click()
    page.get_by_label("Название", exact=True).fill("Мой набор")
    button(page, "Сохранить").click()
    expect(page.get_by_text("Пресет сохранён")).to_be_visible()

    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Бот добавил бы: 1")).to_be_visible()
    expect(page.get_by_text("Пропустил бы: 1")).to_be_visible()
    button(page, "Закрыть").click()
    assert shop.cart == []

    button(page, "Сохранить лог").click()
    expect(page.get_by_text("Лог сохранён")).to_be_visible()
    assert list(panel.home.parent.glob("kazcoins-log-*.txt"))

    panel.stop()
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_label("Разных монет")).to_have_value("7")
    saved = json.loads((panel.home / "settings.json").read_text())
    assert saved["last"]["top"] == 7 and "Мой набор" in json.dumps(saved, ensure_ascii=False)


def test_site_down_is_said_in_words(shop, panel, page):
    shop.__exit__(None, None, None)
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Сайт магазина сейчас недоступен").or_(
        page.get_by_text("Нет подключения к интернету"))).to_be_visible(timeout=15000)
