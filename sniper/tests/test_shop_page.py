import pytest

from kazbot import api, shop_page
from kazbot.shop_page import CartWatch, add_to_cart


@pytest.fixture(scope="module")
def browser(pw):
    b = pw.chromium.launch(channel="chrome", headless=True, args=["--no-proxy-server"])
    yield b
    b.close()


@pytest.fixture
def add(browser, shop, monkeypatch):
    monkeypatch.setattr(shop_page, "BUTTON_WAIT_S", 1)
    monkeypatch.setattr(shop_page, "MODAL_WAIT_S", 1)
    monkeypatch.setattr(shop_page, "CONFIRM_WAIT_S", 2)
    monkeypatch.setattr(shop_page.api, "working_hours", lambda: {"status": shop.open})
    ctx = browser.new_context()
    ctx.add_cookies([{"name": "access_token", "value": "1", "url": shop.url}])
    page = ctx.new_page()
    cart = CartWatch(ctx)

    def run(coin, want_max=False, branch=None, **kw):
        return add_to_cart(page, coin, want_max, branch,
                           page.wait_for_timeout, page.wait_for_timeout, cart, **kw)
    yield run
    ctx.close()


def test_api_reads_fake_shop(shop):
    shop.add_coin(1)
    assert [c["id"] for c in api.catalogue()] == [1]
    assert api.cities() == ["Almaty", "Astana"]
    assert api.diagnose() == "ok"


@pytest.mark.parametrize("mode", ["ok", "quiet_ok", "redirect"])
def test_added(shop, add, mode):
    shop.add_coin(1, branches=["Astana branch", "Almaty branch"]).add_mode = mode
    r = add(shop.coins[0])
    assert (r.status, r.qty, r.branch) == ("added", 1, "Astana branch")
    assert shop.cart == [{"coin": 1, "branch": "Astana branch", "count": 1}]


@pytest.mark.parametrize("mode, status, word", [
    ("error", "retry", "Server error"),
    ("limit", "never", "лимит"),
    ("login", "login", "войти"),
    ("silent", "unsure", "проверьте корзину"),
])
def test_not_added(shop, add, mode, status, word):
    shop.add_coin(1).add_mode = mode
    r = add(shop.coins[0])
    assert r.status == status and word in r.reason
    assert shop.cart == []


def test_named_branch(shop, add):
    shop.add_coin(1, branches=["Astana branch", "Almaty branch"])
    assert add(shop.coins[0], branch="almaty").branch == "Almaty branch"
    shop.cart.clear()
    r = add(shop.coins[0], branch="Shymkent")
    assert r.status == "retry" and "Shymkent" in r.reason


def test_up_to_limit(shop, add):
    """Сайт говорит про каждый филиал только «1», а отдаёт до лимита."""
    shop.add_coin(1).add_coin(2, branches={"Astana branch": 2}).add_coin(3)
    shop.limit = {1: 5, 2: 5, 3: 0}
    assert add(shop.coins[0], want_max=True).qty == 5
    assert add(shop.coins[1], want_max=True).qty == 2            # больше в филиале нет
    r = add(shop.coins[2], want_max=True)
    assert r.status == "never" and "лимит" in r.reason
    assert [c["count"] for c in shop.cart] == [5, 2]


def test_branch_without_the_coin_is_skipped(shop, add):
    """У «Empty branch» тоже есть «+», и стоит он первым."""
    shop.add_coin(1)
    assert add(shop.coins[0]).branch == "Astana branch"
    r = add({"id": 1}, branch="Empty")
    assert r.status == "never" and r.reason == "уже лежит в корзине"
    shop.cart.clear()
    r = add(shop.coins[0], branch="Empty")
    assert r.status == "retry" and "нет в филиале" in r.reason and shop.cart == []


def test_no_branch_has_coin(shop, add):
    shop.add_coin(1, branches=[])
    r = add(shop.coins[0])
    assert r.status == "retry" and "филиала не открылось" in r.reason


def test_button_missing(shop, add, monkeypatch):
    monkeypatch.setattr(shop_page, "OPEN_BUTTON", shop_page.re.compile("Нет такой кнопки"))
    shop.add_coin(1)
    r = add(shop.coins[0])
    assert r.status == "retry" and "не нашёл кнопку" in r.reason
    shop.open = False                                            # закрытый магазин прячет кнопки
    r = add(shop.coins[0])
    assert r.status == "wait" and r.reason == shop_page.SHOP_CLOSED


def test_dead_page_is_not_a_failed_try(add, monkeypatch):
    monkeypatch.setattr(shop_page.api, "SITE", "http://127.0.0.1:9")
    r = add({"id": 1})
    assert r.status == "wait" and "VPN" in r.reason


ROWS = [{"name": "Astana branch", "text": "Astana branch\n+", "plus": 1},
        {"name": "Almaty branch", "text": "Almaty branch\n+", "plus": 2},
        {"name": "Oral branch", "text": "Oral branch\n+", "plus": None}]


@pytest.mark.parametrize("kw, expect", [
    (dict(), ["Astana branch"]),
    (dict(branch="almaty"), ["Almaty branch"]),
    (dict(branch="Oral"), []),
    (dict(places=["Almaty"]), ["Almaty branch"]),
    (dict(places=["Oral"]), []),                                  # разобрали: другой не берём
    (dict(places=["Филиал Алматы"]), ["Astana branch"]),          # имена не совпали
    (dict(places=["Almaty"], several=True), ["Almaty branch", "Astana branch"]),
    (dict(places=["Oral"], several=True), ["Astana branch", "Almaty branch"]),
    (dict(stock={"Astana branch": 0, "Almaty branch": 1}), ["Almaty branch"]),
    (dict(places=["Astana"], stock={"Astana branch": 0}), []),
])
def test_choose_rows(kw, expect):
    got = shop_page.choose_rows(ROWS, **{"branch": None, "places": (), "several": False, **kw})
    assert [r["name"] for r in got] == expect


def test_several_branches_in_one_add(shop, add):
    shop.add_coin(1, branches={"Astana branch": 2, "Almaty branch": 9}).limit = 5
    r = add(shop.coins[0], want_max=True, places=["Astana", "Almaty"], several=True)
    assert (r.status, r.qty, r.branches) == ("added", 5, ["Astana branch", "Almaty branch"])
    assert r.branch == "Astana branch (2), Almaty branch (3)"
    assert [(c["branch"], c["count"]) for c in shop.cart] == [("Astana branch", 2), ("Almaty branch", 3)]
    assert shop.count("POST /api/cart/add/1") == 1


def test_cap_from_budget(shop, add):
    shop.add_coin(1)
    assert add(shop.coins[0], want_max=True, cap=2).qty == 2


def test_quantity_is_what_the_page_really_sent(shop, add, monkeypatch):
    shop.add_coin(1)
    monkeypatch.setattr(CartWatch, "_sent_count", staticmethod(lambda req: 1))
    assert add(shop.coins[0], want_max=True).qty == 1
