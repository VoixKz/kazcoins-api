"""Пульт целиком: окно, бот и учебный магазин."""

import json

import pytest
from playwright.sync_api import expect

from panel_kit import PanelProc


@pytest.fixture
def panel(shop, tmp_path):
    shop.auto_login = True
    p = PanelProc(shop, tmp_path)
    (p.home / "settings.json").write_text(json.dumps({"last": {"profile": p.profile, "top": 2, "keep_on": False}}), encoding="utf-8")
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
    saved = json.loads((panel.home / "settings.json").read_text(encoding="utf-8"))
    assert saved["last"]["top"] == 7 and "Мой набор" in json.dumps(saved, ensure_ascii=False)


def test_site_down_is_said_in_words(shop, panel, page):
    shop.__exit__(None, None, None)
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Сайт магазина сейчас недоступен").or_(
        page.get_by_text("Нет подключения к интернету"))).to_be_visible(timeout=15000)


def choose(page, label, option):
    page.get_by_label(label, exact=True).click()
    page.get_by_role("option", name=option, exact=True).click()


def test_whole_day_while_the_shop_is_open(shop, panel, page):
    """Собрал, человек оплатил, бот ищет дальше сам. Потом кнопкой."""
    (panel.home / "settings.json").write_text(json.dumps({"last": {
        "profile": panel.profile, "after_first_minutes": 1}}), encoding="utf-8")
    shop.closes = "23:59:00"
    shop.add_coin(901, "2026-10-01", name="ALPHA")
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Магазин открыт до 23:59, начинаю сразу")).to_be_visible(timeout=10000)
    expect(page.get_by_label("Время старта")).to_be_hidden()
    expect(page.get_by_role("checkbox", name="После оплаты искать дальше")).to_be_checked()
    button(page, "Запустить").click()
    button(page, "Перейти к оплате").click(timeout=30000)
    expect(button(page, "Искать дальше")).to_be_enabled(timeout=15000)
    expect(page.get_by_text("после оплаты буду искать дальше до 23:59")).to_be_visible()
    shop.cart.clear()                                         # заказ оформлен, корзина пустая
    expect(page.get_by_text("Ищу дальше до 23:59")).to_be_visible(timeout=15000)
    expect(page.get_by_text("Раньше за этот запуск")).to_be_visible()
    shop.add_coin(902, "2026-10-02", name="BETA")
    button(page, "Перейти к оплате").click(timeout=30000)
    button(page, "Искать дальше").click(timeout=15000)
    expect(button(page, "Остановить")).to_be_enabled(timeout=15000)
    assert [c["coin"] for c in shop.cart] == [902]


def test_maximum_preset_from_test_to_cart(shop, panel, page):
    shop.exact, shop.limit = True, {901: 5, 902: 2}
    base, silver = {"material_type": {"name": "Base metals"}, "quality": {"name": "proof-like"}}, \
        {"material_type": {"name": "Silver"}}
    shop.add_coin(901, "2026-10-01", {"Astana branch": 1, "Almaty branch": 3}, name="ALPHA", price=1000,
                  quantity=4, **base)
    shop.add_coin(902, "2026-09-01", {"Almaty branch": 9}, name="BETA", price=2000, quantity=9, **silver)
    panel.start()
    page.goto(panel.url)
    choose(page, "Пресет", "Максимум монет")
    expect(page.get_by_text("Как можно больше штук. Сначала филиал")).to_be_visible()
    expect(page.get_by_label("Разных монет")).to_have_value("50")

    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Всего 6 шт. примерно на 8\u00a0000\u00a0₸. Филиал: Almaty branch, "
                            "недостающее: Astana branch")).to_be_visible()
    expect(page.get_by_text("Точный лимит сайт показывает только после входа")).to_be_visible()
    button(page, "Закрыть").click()
    assert shop.cart == []
    saved = json.loads((panel.home / "settings.json").read_text(encoding="utf-8"))["last"]
    assert saved["branch_mode"] == "many" and saved["profile"] == panel.profile and saved["keep_on"] is False

    page.get_by_label("Разных монет").fill("2")
    expect(page.get_by_text("Как можно больше штук. Сначала филиал")).to_be_hidden()
    button(page, "Запустить").click()
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=30000)
    assert sorted((c["coin"], c["branch"], c["count"]) for c in shop.cart) == [
        (901, "Almaty branch", 3), (901, "Astana branch", 1), (902, "Almaty branch", 2)]
    expect(page.get_by_text("Всего 6 шт. на 8\u00a0000\u00a0₸")).to_be_visible()
    expect(page.get_by_text("Филиалов: 2, это разные заказы. Начните с «Almaty branch»")).to_be_visible()


def test_rare_by_mintage_and_budget_fields(shop, panel, page):
    shop.add_coin(901, "2026-10-01", name="ALPHA", circulation=5000, price=100)
    shop.add_coin(902, "2015-09-01", name="BETA", circulation=500, price=700)
    panel.start()
    page.goto(panel.url)
    choose(page, "Пресет", "Редкие по тиражу")
    expect(page.get_by_text("тираж 500", exact=True)).to_be_visible(timeout=10000)
    expect(page.get_by_text("ALPHA")).to_be_hidden()
    page.get_by_label("Не дороже").fill("1500")
    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Всего 2 шт. примерно на 1\u00a0400\u00a0₸")).to_be_visible()
    expect(page.get_by_text("тираж больше выбранного")).to_be_visible()
