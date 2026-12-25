"""Пульт целиком: окно, бот и учебный магазин."""

import json
import os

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
    expect(page.get_by_text("Вход выполнен, действует до")).to_be_visible()
    expect(page.get_by_text("примерно осталось на оплату")).to_be_visible()
    expect(button(page, "Показать корзину")).to_be_enabled()
    expect(page.get_by_label("Разных монет")).to_be_disabled()

    # Пульт упал и открыт заново: бот жив, корзина и таймер на месте.
    panel.stop()
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=10000)
    expect(page.get_by_text("ALPHA, 1 шт., Астана")).to_be_visible()
    expect(page.get_by_text("примерно осталось на оплату")).to_be_visible()
    assert len(shop.cart) == 2


def test_checkout_before_search_ends(shop, panel, page):
    (panel.home / "settings.json").write_text(json.dumps(
        {"last": {"profile": panel.profile, "top": 2, "keep_on": False, "after_first_minutes": 10}}), encoding="utf-8")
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

    page.get_by_role("tab", name="Лог", exact=True).click()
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
    expect(page.get_by_role("checkbox", name="После оплаты искать дальше")).to_be_checked()
    button(page, "Запустить").click()
    button(page, "Перейти к оплате").click(timeout=30000)
    expect(button(page, "Искать дальше")).to_be_enabled(timeout=15000)
    expect(page.get_by_text("после оплаты буду искать дальше до 23:59")).to_be_visible()
    shop.pay = True                                           # человек оформил заказ, корзина пустая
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
    expect(page.get_by_text("Всего 6 шт. примерно на 8\u00a0000\u00a0₸. Филиал: Алматы, "
                            "недостающее: Астана")).to_be_visible()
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
    expect(page.get_by_text("Филиалов: 2, это разные заказы. Начните с «Алматы»")).to_be_visible()


def test_rare_by_mintage_and_budget_fields(shop, panel, page):
    shop.add_coin(901, "2026-10-01", name="ALPHA", circulation=5000, price=100)
    shop.add_coin(902, "2015-09-01", name="BETA", circulation=500, price=700)
    panel.start()
    page.goto(panel.url)
    choose(page, "Пресет", "Редкие по тиражу")
    choose(page, "Какие показать", "Подходят под настройки")
    expect(page.get_by_text("тираж\u00a0500")).to_be_visible(timeout=10000)
    expect(page.get_by_text("ALPHA")).to_be_hidden()
    page.get_by_label("Не дороже").fill("1500")
    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Всего 2 шт. примерно на 1\u00a0400\u00a0₸")).to_be_visible()
    expect(page.get_by_text("тираж больше выбранного")).to_be_visible()


def row(page, name):
    return page.locator(".coin-row.pickable").filter(has_text=name)


def test_pick_coins_in_the_catalogue_and_buy_them(shop, panel, page):
    shop.exact, shop.limit = True, {901: 2, 902: 10, 903: 2}
    silver, base = {"material_type": {"name": "Silver"}}, {"material_type": {"name": "Base metals"}}
    shop.add_coin(901, "2026-10-01", {"Astana branch": 9}, name="ALPHA", price=41000, quantity=9, **silver)
    shop.add_coin(902, "2015-09-01", {"Astana branch": 9}, name="BETA", price=1000, quantity=9, **base)
    shop.add_coin(903, "2026-11-01", {"Astana branch": 9}, name="GAMMA", price=2000, quantity=9, **silver)
    panel.start()
    page.goto(panel.url)
    names = page.locator(".coin-row .name")
    expect(names).to_have_text(["GAMMA", "ALPHA", "BETA"], timeout=10000)
    choose(page, "Порядок", "Сначала дешёвые")
    expect(names).to_have_text(["BETA", "GAMMA", "ALPHA"])
    page.get_by_label("Поиск монеты").fill("серебро alp")
    expect(names).to_have_text(["ALPHA"])

    row(page, "ALPHA").get_by_role("checkbox").click()          # предлагает обычный лимит серебра
    expect(page.get_by_label("Штук, ALPHA")).to_have_value("2")
    expect(page.get_by_role("radio", name="Отмеченные в каталоге")).to_be_checked()
    expect(page.get_by_label("Разных монет")).to_be_hidden()
    page.get_by_label("Поиск монеты").fill("")
    row(page, "BETA").get_by_text("BETA").click()
    expect(page.get_by_label("Штук, BETA")).to_have_value("10")
    page.get_by_label("Штук, BETA").fill("3")
    expect(page.locator(".chosen")).to_contain_text("Отмечено монет: 2, всего 5 шт. на 85\u00a0000\u00a0₸")

    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Бот добавил бы: 2")).to_be_visible()
    expect(page.get_by_text("3 шт. по 1\u00a0000\u00a0₸")).to_be_visible()
    expect(page.get_by_text("Пропустил бы")).to_be_hidden()
    button(page, "Закрыть").click()
    button(page, "Запустить").click()
    expect(page.get_by_text("Монеты в корзине")).to_be_visible(timeout=30000)
    assert sorted((c["coin"], c["count"]) for c in shop.cart) == [(901, 2), (902, 3)]
    expect(row(page, "ALPHA")).to_contain_text("лимит 2")       # после входа лимит точный


def test_own_branch_and_timer(shop, panel, page):
    shop.add_coin(901, "2026-10-01", {"Pavlodar branch": 1}, name="ALPHA")
    shop.add_coin(902, "2026-10-01", {"Pavlodar branch": 0, "Atyrau branch": 1}, name="BETA")
    shop.closes = "23:59:00"
    panel.start()
    page.goto(panel.url)
    page.get_by_text("Только тот, что выберу я").click()
    choose(page, "Филиал", "Павлодар")
    button(page, "Тест без покупки").click()
    expect(page.get_by_text("Филиал: Павлодар")).to_be_visible()
    expect(page.get_by_text("нет в филиале «Павлодар»")).to_be_visible()
    button(page, "Закрыть").click()
    page.get_by_text("Дополнительно").click()
    page.get_by_label("Таймер от запуска").fill("15")
    expect(page.get_by_text("Таймер остановит бота в")).to_be_visible()
    shop.coins[0]["quantity"] = 0                               # пока купить нечего
    button(page, "Запустить").click()
    expect(page.get_by_text("осталось по таймеру")).to_be_visible(timeout=20000)
    expect(page.locator(".coin-time")).to_contain_text("14:")
    shop.coins[0]["quantity"] = 5
    expect(page.get_by_text("примерно осталось на оплату")).to_be_visible(timeout=30000)
    assert [(c["coin"], c["branch"]) for c in shop.cart] == [(901, "Pavlodar branch")]


def test_captcha_fresh_login_and_notice(shop, panel, page):
    """Магазин закрыт: видно объявление и до скольки действует вход. Открылся: бот зовёт поставить галочку."""
    shop.add_coin(901, name="ALPHA").add_mode = "captcha"
    shop.open, shop.notice = False, "<p>Магазин не работает с 28 декабря</p>"
    panel.start()
    page.goto(panel.url)
    expect(page.get_by_text("Объявление магазина: Магазин не работает с 28 декабря")).to_be_visible(timeout=15000)
    button(page, "Запустить").click()
    expect(button(page, "Войти заново")).to_be_enabled(timeout=30000)
    shop.open = True
    expect(page.get_by_text("Нужна ваша помощь", exact=True)).to_be_visible(timeout=40000)
    expect(page.get_by_text("Без неё сайт не положит монету в корзину")).to_be_visible()
    if shots := os.environ.get("KAZCOINS_SHOTS"):
        page.screenshot(path=f"{shots}/captcha.png")
    button(page, "Остановить").click()
    expect(page.get_by_text("Остановлено", exact=True).first).to_be_visible(timeout=15000)
    assert shop.cart == []
