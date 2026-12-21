import threading
import time
from datetime import timedelta

import pytest

import sniper
from kazbot import hunt as hunt_mod
from kazbot import shop_page
from kazbot.hunt import BrowserGone, Hunt, StopHunt
from kazbot.link import BotState
from kazbot.schedule import now_almaty

FAST = ["--no-wait", "--interval-ms", "300", "--skip-preflight", "--max-minutes", "1"]


class Kit:
    """Бот на учебном магазине. Ожидание оплаты заменено на снимок того, что получилось."""

    def __init__(self, pw, shop, profile):
        self.shop, self.state = shop, BotState()
        self.h = Hunt(pw, self.state, headless=True)
        self.h.open(str(profile))
        self.paid = None                       # True/False: открывал ли бот корзину сам
        self.h._checkout = self._checkout

    def _checkout(self, open_cart):
        self.paid = open_cart
        if open_cart:
            self.h._show_cart()

    def login(self):
        self.h.ctx.add_cookies([{"name": "access_token", "value": str(self.shop.session),
                                 "url": self.shop.url}])
        self.h._login_checked = 0
        return self

    def run(self, *args):
        self.h.run(sniper.parse_args([*FAST, *args]))
        return self

    def later(self, seconds, cmd):
        threading.Timer(seconds, lambda: self.h.commands.put((cmd, []))).start()

    def on_pump(self, when, action):
        """Один раз выполняет action в потоке браузера, когда when() станет правдой."""
        orig, done = self.h.pump, []

        def pump(ms):
            if not done and when():
                done.append(1)
                action()
            orig(ms)
        self.h.pump = pump


@pytest.fixture
def kit(pw, shop, tmp_path, monkeypatch):
    monkeypatch.setattr(shop_page, "BUTTON_WAIT_S", 1)
    monkeypatch.setattr(shop_page, "MODAL_WAIT_S", 0.6)
    monkeypatch.setattr(shop_page, "CONFIRM_WAIT_S", 2)
    k = Kit(pw, shop, tmp_path / "profile")
    yield k
    k.h.close()


def cart(shop):
    return [(c["coin"], c["branch"]) for c in shop.cart]


def test_one_branch_for_all_then_opens_cart(kit, shop):
    shop.add_coin(1, "2026-12-01", ["Almaty", "Astana"]).add_coin(2, "2026-12-20", ["Astana"])
    kit.login().run("--top", "2")
    assert cart(shop) == [(2, "Astana"), (1, "Astana")]
    assert kit.paid is True
    assert any(p.url.endswith("/en/checkout") for p in kit.h.ctx.pages)


def test_any_branch(kit, shop):
    shop.add_coin(1, "2026-12-01", ["Almaty"]).add_coin(2, "2026-12-20", ["Astana"])
    kit.login().run("--top", "2", "--branch-mode", "any")
    assert cart(shop) == [(2, "Astana"), (1, "Almaty")]


def test_named_branch_beats_any(kit, shop):
    shop.add_coin(1, branches=["Astana", "Almaty"])
    kit.login().run("--top", "1", "--branch-mode", "any", "--branch", "Almaty")
    assert cart(shop) == [(1, "Almaty")]


def test_failed_coin_does_not_take_a_slot_or_fix_branch(kit, shop):
    shop.add_coin(1, "2026-12-01", ["Almaty"]).add_coin(2, "2026-12-20", ["Astana"])
    shop.add_mode = {2: "error"}
    kit.login().run("--top", "1")
    assert cart(shop) == [(1, "Almaty")]


def test_gives_up_after_three_tries(kit, shop):
    shop.add_coin(1).add_mode = "error"
    kit.later(9, "stop")
    with pytest.raises(StopHunt):
        kit.login().run()
    assert shop.count("POST /api/cart/add/1") == 3
    assert kit.state.get("failed")[0]["reason"] == "сайт отказал: Server error"


def test_unsure_is_not_repeated_and_keeps_chrome(kit, shop):
    shop.add_coin(1).add_mode = "silent"
    kit.later(25, "stop")                    # при ошибке бот повторял бы попытки без конца
    kit.login().run("--after-first-minutes", "0.02")
    assert kit.state.get("unsure") is True and kit.paid is True
    assert shop.count("GET /en/catalog/1") == 1


def test_no_adding_without_login(kit, shop):
    shop.add_coin(1)
    kit.on_pump(lambda: shop.count("GET /api/catalogue") >= 3, kit.login)
    seen = []
    orig = kit.h._try
    kit.h._try = lambda c, o: (seen.append(shop.count("GET /api/catalogue")), orig(c, o))
    kit.run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")] and seen[0] >= 3


def test_rejected_login_waits_for_new_one(kit, shop):
    shop.add_coin(1)
    kit.login()
    shop.session = 5                                  # сайт больше не принимает старый вход
    kit.on_pump(lambda: "Вход истёк" in kit.state.get("message"), kit.login)
    kit.run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")]
    assert shop.count("POST /api/cart/add/1") == 2


def test_stops_searching_after_first_coin(kit, shop):
    shop.add_coin(1)
    t = time.time()
    kit.login().run("--top", "5", "--after-first-minutes", "0.03")
    assert cart(shop) == [(1, "Astana branch")] and kit.paid is True
    assert time.time() - t < 20
    assert kit.state.get("cart_until")


def test_stop_before_and_after_first_coin(kit, shop):
    kit.later(1, "stop")
    with pytest.raises(StopHunt):
        kit.login().run()
    shop.add_coin(1)
    kit.on_pump(lambda: kit.h.has_cart, lambda: kit.h.commands.put(("stop", [])))
    kit.run("--top", "5")
    assert kit.paid is False and kit.h.ctx.pages


def test_person_opens_cart_in_own_tab(kit, shop):
    shop.add_coin(1)
    kit.on_pump(lambda: kit.h.has_cart,
                lambda: kit.h.ctx.new_page().goto(shop.url + "/en/checkout"))
    kit.login().run("--top", "5")
    assert kit.paid is False


def test_cart_before_first_coin_does_not_stop(kit, shop):
    kit.h.ctx.new_page().goto(shop.url + "/en/checkout")
    shop.add_coin(1)
    kit.login().run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")]


def test_site_redirect_keeps_cart_tab(kit, shop):
    shop.add_coin(1, "2026-12-01").add_coin(2, "2026-12-20").add_mode = "redirect"
    first = kit.h.page
    kit.login().run("--top", "2")
    assert len(shop.cart) == 2
    assert first.url.endswith("/en/checkout")         # вкладку с корзиной бот не увёл


def test_closed_tab_is_replaced(kit, shop):
    kit.h.ctx.new_page()
    kit.on_pump(lambda: True, kit.h.page.close)
    kit.on_pump(lambda: kit.h.page.is_closed(), lambda: shop.add_coin(1))
    kit.login().run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")]


def test_window_closed(kit, shop):
    kit.on_pump(lambda: True, lambda: [p.close() for p in kit.h.ctx.pages])
    with pytest.raises(BrowserGone):
        kit.login().run()


def test_waits_for_start_with_chrome_open_and_checks_before(kit, shop, monkeypatch):
    shop.add_coin(1)
    start = now_almaty() + timedelta(seconds=4)
    monkeypatch.setattr(hunt_mod, "next_start", lambda *a: (start, "wait"))
    kit.login()
    stages = []
    orig = kit.state.update
    monkeypatch.setattr(kit.state, "update",
                        lambda **kw: (stages.append((kw.get("stage"), now_almaty())), orig(**kw)))
    kit.h.run(sniper.parse_args(["--top", "1", "--preflight-sec", "2", "--interval-ms", "300"]))
    first = next(t for s, t in stages if s == "searching")
    assert timedelta(0) <= first - start < timedelta(seconds=1)
    assert any(s == "waiting" for s, _ in stages)
    assert cart(shop) == [(1, "Astana branch")]


def test_start_in_the_past_begins_at_once(kit, shop, monkeypatch):
    """Компьютер проспал время старта."""
    shop.add_coin(1)
    monkeypatch.setattr(hunt_mod, "next_start", lambda *a: (now_almaty() - timedelta(minutes=7), "now"))
    kit.login()
    kit.h.run(sniper.parse_args(["--top", "1", "--interval-ms", "300"]))
    assert cart(shop) == [(1, "Astana branch")]
