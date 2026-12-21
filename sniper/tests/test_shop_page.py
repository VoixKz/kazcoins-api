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
    ctx = browser.new_context()
    ctx.add_cookies([{"name": "access_token", "value": "1", "url": shop.url}])
    page = ctx.new_page()
    cart = CartWatch(ctx)

    def run(coin, want_max=False, branch=None):
        return add_to_cart(page, coin, want_max, branch,
                           page.wait_for_timeout, page.wait_for_timeout, cart)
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
    r = add(shop.coins[0], branch="Shymkent")
    assert r.status == "retry" and "Shymkent" in r.reason


def test_up_to_limit(shop, add):
    shop.add_coin(1)
    assert add(shop.coins[0], want_max=True).qty == 3
    shop.coins[0]["quantity"] = 2
    assert add(shop.coins[0], want_max=True).qty == 2
    shop.limit = 0
    assert add(shop.coins[0]).status == "never"


def test_no_branch_has_coin(shop, add):
    shop.add_coin(1, branches=[])
    r = add(shop.coins[0])
    assert r.status == "retry" and "филиале" in r.reason


def test_button_missing(shop, add, monkeypatch):
    monkeypatch.setattr(shop_page, "OPEN_PATTERNS", ["Нет такой кнопки"])
    shop.add_coin(1)
    r = add(shop.coins[0])
    assert r.status == "retry" and "не нашёл кнопку" in r.reason
