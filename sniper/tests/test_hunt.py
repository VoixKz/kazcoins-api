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
        self.real_checkout, self.h._checkout = self.h._checkout, self._checkout

    def _checkout(self, open_cart, go_on=False):
        self.paid, self.go_on = open_cart, go_on
        if open_cart:
            self.h._show_cart()
        return False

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
    assert any(p.url.endswith("/en/cart") for p in kit.h.ctx.pages)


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
    shop.add_coin(1).add_mode = "slow"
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
    assert shop.count("POST /api/cart/add/1") == 1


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
    kit.h.run(sniper.parse_args(["--at", "10:00", "--top", "1", "--preflight-sec", "2", "--interval-ms", "300"]))
    first = next(t for s, t in stages if s == "searching")
    assert timedelta(0) <= first - start < timedelta(seconds=1)
    assert any(s == "waiting" for s, _ in stages)
    assert cart(shop) == [(1, "Astana branch")]


def test_start_in_the_past_begins_at_once(kit, shop, monkeypatch):
    """Компьютер проспал время старта."""
    shop.add_coin(1)
    monkeypatch.setattr(hunt_mod, "next_start", lambda *a: (now_almaty() - timedelta(minutes=7), "now"))
    kit.login()
    kit.h.run(sniper.parse_args(["--at", "10:00", "--top", "1", "--interval-ms", "300"]))
    assert cart(shop) == [(1, "Astana branch")]


def taken(shop):
    return sorted((c["coin"], c["branch"], c["count"]) for c in shop.cart)


MAX = ["--no-rare-only", "--qty", "max", "--order", "count", "--after-first-minutes", "0.05"]


def test_best_branch_gets_the_whole_order(kit, shop):
    shop.exact = True
    shop.add_coin(1, branches={"Astana": 1, "Almaty": 3}).add_coin(2, branches={"Astana": 1, "Almaty": 2})
    shop.add_coin(3, branches={"Astana": 2})
    kit.login().run(*MAX, "--branch-mode", "best")
    assert taken(shop) == [(1, "Almaty", 3), (2, "Almaty", 2)]
    assert kit.state.get("left") == [{"id": 3, "reason": "нет в филиале «Алматы»"}]


def test_maximum_takes_missing_pieces_elsewhere(kit, shop):
    shop.exact = True
    shop.limit = {1: 5, 2: 2}
    shop.add_coin(1, branches={"Astana": 1, "Almaty": 3, "Oral": 1})
    shop.add_coin(2, branches={"Astana": 2, "Almaty": 2}, quantity=4)
    kit.login().run(*MAX, "--branch-mode", "many", "--top", "2")
    assert taken(shop) == [(1, "Almaty", 3), (1, "Astana", 1), (1, "Oral", 1), (2, "Almaty", 2)]
    assert shop.cart[0]["coin"] == 2                  # сначала то, что целиком в главном филиале
    assert kit.state.get("branch") == "Almaty"


@pytest.mark.parametrize("mode, expect", [
    ("best", [(1, "Almaty", 5), (2, "Almaty", 3)]),
    ("many", [(1, "Almaty", 5), (2, "Almaty", 3), (2, "Oral", 2), (3, "Oral", 4)]),
])
def test_maximum_when_the_site_only_says_yes_or_no(kit, shop, mode, expect):
    """Так сайт отвечает сейчас: вместо остатков 1 и 0. До лимита добирает сама страница."""
    shop.limit = 5
    shop.add_coin(1, branches={"Almaty": 9}).add_coin(2, branches={"Almaty": 3, "Oral": 9})
    shop.add_coin(3, branches={"Oral": 4, "Almaty": 0})
    kit.login().run(*MAX, "--branch-mode", mode, "--top", "3")
    assert taken(shop) == expect


@pytest.mark.parametrize("mode", ["best", "many"])
def test_unknown_stock_answer_still_buys(kit, shop, mode):
    shop.stock_answer = "odd"
    shop.add_coin(1, "2026-12-20", ["Oral", "Almaty"]).add_coin(2, "2026-12-01", ["Almaty", "Oral"])
    kit.login().run(*MAX, "--branch-mode", mode, "--top", "2")
    assert taken(shop) == ([(1, "Oral", 3), (2, "Oral", 3)] if mode == "best" else
                           [(1, "Oral", 3), (2, "Almaty", 3)])


def test_other_branch_names_on_the_page(kit, shop):
    shop.exact = True
    shop.rename = lambda name: {"Astana": "Capital", "Almaty": "South"}[name]
    shop.add_coin(1, "2026-12-20", {"Astana": 1, "Almaty": 9}).add_coin(2, "2026-12-01", {"Almaty": 9, "Astana": 1})
    kit.login().run(*MAX, "--branch-mode", "best", "--top", "2")
    assert taken(shop) == [(1, "Capital", 1), (2, "Capital", 1)]     # всё равно один филиал


def test_budget_is_never_exceeded(kit, shop):
    shop.add_coin(1, price=300).add_coin(2, price=1000).add_coin(3, price=5000)
    kit.later(30, "stop")
    kit.login().run("--no-rare-only", "--qty", "max", "--order", "cheap", "--budget", "3000")
    assert taken(shop) == [(1, "Astana branch", 3), (2, "Astana branch", 2)]
    assert kit.paid is True


def test_search_time_also_limits_a_long_list(kit, shop):
    """Много монет сразу: время на оплату не должно уйти на добавление."""
    for i in range(1, 13):
        shop.add_coin(i)
    kit.login().run("--top", "12", "--after-first-minutes", "0.04")
    assert 1 <= len(shop.cart) < 12 and kit.paid is True


def test_site_is_not_asked_about_the_same_coin_again_and_again(kit, shop):
    shop.add_coin(1, branches={"Astana": 0}).add_coin(2, branches={"Astana": 0})
    kit.later(6, "stop")
    with pytest.raises(StopHunt):
        kit.login().run(*MAX, "--branch-mode", "many")
    assert shop.count("GET /api/catalogue") > 5
    assert shop.count("GET /api/coin/") == 2


def test_slow_site_does_not_block_the_stop_button(kit, shop, monkeypatch):
    shop.add_coin(1)
    monkeypatch.setattr(hunt_mod.api, "branch_stock", lambda i: time.sleep(4))
    kit.later(2, "stop")
    t = time.time()
    with pytest.raises(StopHunt):
        kit.login().run(*MAX, "--branch-mode", "best")
    assert time.time() - t < 3.5


def test_changed_stock_is_asked_again_but_not_at_once(kit, shop, monkeypatch):
    shop.add_coin(1)
    asked = lambda: shop.count("GET /api/coin/1")
    kit.h._learn(shop.coins)
    shop.coins[0]["quantity"] = 4
    kit.h._learn(shop.coins)
    assert asked() == 1
    monkeypatch.setattr(hunt_mod, "ASK_AGAIN_S", 0)
    kit.h._learn(shop.coins)
    kit.h._learn(shop.coins)
    assert asked() == 2
    monkeypatch.setattr(hunt_mod, "STOCK_OLD_S", 0)      # ответ устарел
    kit.h._learn(shop.coins)
    assert asked() == 3


# ------------------------------------------------------------ работа с 10:00 до 13:00

def test_closed_shop_is_not_touched_until_it_opens(kit, shop):
    shop.add_coin(1).open = False
    kit.on_pump(lambda: shop.count("GET /api/catalogue") >= 4, lambda: setattr(shop, "open", True))
    kit.login().run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")]
    assert shop.count("GET /en/catalog/1") == 1 and not kit.state.get("failed")


def test_works_until_the_end_of_the_window(kit, shop, monkeypatch):
    """Запустили посреди окна: ищет сразу и только до конца, а не ещё три часа."""
    now = now_almaty()
    monkeypatch.setattr(hunt_mod, "next_start", lambda *a: (now - timedelta(minutes=50), "now"))
    monkeypatch.setattr(hunt_mod, "minutes_between", lambda a, b: 180)
    kit.login()
    real = hunt_mod.now_almaty
    end = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if end.date() != now.date():
        pytest.skip("полночь")
    shift = end - now - timedelta(seconds=3)            # до конца окна осталось три секунды
    monkeypatch.setattr(hunt_mod, "now_almaty", lambda: real() + shift)
    kit.later(20, "stop")
    kit.h.run(sniper.parse_args([*FAST[1:], "--until", f"{end:%H:%M}"]))
    assert kit.state.get("stage") == "finished" and kit.state.get("until") == end.isoformat()
    assert shop.count("GET /api/catalogue") >= 2


SHOP = ["--shop-hours", "--interval-ms", "300", "--skip-preflight"]


def soon_or_late(minutes):
    return f"{now_almaty() + timedelta(minutes=minutes):%H:%M}:00"


def test_works_while_the_shop_is_open_whatever_the_clock_says(kit, shop):
    """Часы закрытия прошли, а магазин продаёт: работаем. Закрылся: заканчиваем."""
    if now_almaty().hour < 1:
        pytest.skip("полночь")
    shop.closes = soon_or_late(-30)
    kit.on_pump(lambda: shop.count("GET /api/catalogue") >= 4, lambda: shop.add_coin(1))
    kit.login()
    kit.h.run(sniper.parse_args([*SHOP, "--top", "1"]))
    assert cart(shop) == [(1, "Astana branch")]


def test_ends_when_the_shop_closes(kit, shop, monkeypatch):
    if now_almaty().hour < 1:
        pytest.skip("полночь")
    monkeypatch.setattr(hunt_mod, "HOURS_S", 0.5)
    shop.closes = soon_or_late(-1)
    kit.on_pump(lambda: shop.count("GET /api/catalogue") >= 3, lambda: setattr(shop, "open", False))
    kit.later(20, "stop")
    kit.login()
    kit.h.run(sniper.parse_args(SHOP))
    assert kit.state.get("message") == "Магазин закрылся, ничего не поймали"


def test_break_in_the_middle_of_the_day_is_waited_out(kit, shop, monkeypatch):
    if now_almaty().hour >= 23:
        pytest.skip("полночь")
    monkeypatch.setattr(hunt_mod, "HOURS_S", 0.5)
    shop.closes = soon_or_late(30)
    seen = lambda n: lambda: shop.count("GET /api/catalogue") >= n

    def back():
        shop.add_coin(1).open = True
    kit.on_pump(seen(3), lambda: setattr(shop, "open", False))
    kit.on_pump(seen(8), back)
    kit.login()
    kit.h.run(sniper.parse_args([*SHOP, "--top", "1"]))
    assert cart(shop) == [(1, "Astana branch")]


def test_shop_opened_earlier_than_planned(kit, shop, monkeypatch):
    monkeypatch.setattr(hunt_mod, "HOURS_WAIT_S", 0.5)
    shop.add_coin(1).open = False
    monkeypatch.setattr(hunt_mod, "shop_start",
                        lambda now, hours: (now + timedelta(hours=20), "wait", "Старт завтра в 10:00"))
    kit.on_pump(lambda: kit.state.get("stage") == "waiting", lambda: setattr(shop, "open", True))
    kit.login()
    kit.h.run(sniper.parse_args([*SHOP, "--top", "1"]))
    assert cart(shop) == [(1, "Astana branch")]


def test_buys_exactly_the_marked_coins(kit, shop):
    shop.exact, shop.limit = True, {1: 5, 2: 2, 3: 5}
    for cid in (1, 2, 3, 4):
        shop.add_coin(cid, "2026-12-0%d" % cid, {"Astana branch": 9}, quantity=9)
    kit.login().run("--pick", "1:3", "--pick", "2:7", "--pick", "4:1")
    assert sorted((c["coin"], c["count"]) for c in shop.cart) == [(1, 3), (2, 2), (4, 1)]
    assert kit.state.get("limits") == {"1": 5, "2": 2} | {k: v for k, v in kit.state.get("limits").items() if k == "4"}


def test_timer_runs_from_launch_and_stops_the_wait(kit, shop, monkeypatch):
    """Таймер идёт с запуска: магазин так и не открылся, бот остановился сам."""
    shop.add_coin(1).open = False
    monkeypatch.setattr(hunt_mod, "shop_start",
                        lambda now, hours: (now + timedelta(hours=20), "wait", "Магазин откроется завтра"))
    args = sniper.parse_args([*SHOP, "--timer", "5"])
    args.timer = 0.05                       # три секунды
    kit.later(20, "stop")
    kit.login().h.run(args)
    assert kit.state.get("message") == "Время таймера вышло, ничего не поймали"
    assert shop.cart == [] and kit.state.get("timer_until")


def test_timer_does_not_interrupt_buying(kit, shop):
    shop.add_coin(1).add_coin(2)
    kit.login().h.run(sniper.parse_args([*SHOP, "--timer", "5", "--top", "2"]))
    assert len(shop.cart) == 2


def day(kit, *args):
    """Весь день с настоящим ожиданием оплаты. Заканчивается, когда человек закрывает Chrome."""
    kit.h._checkout = kit.real_checkout
    with pytest.raises(BrowserGone):
        kit.login().h.run(sniper.parse_args([*SHOP, "--keep-on", *args]))


def order(kit):
    """Человек оформляет заказ на странице корзины."""
    tab = next(p for p in kit.h.ctx.pages if p.url.endswith("/en/cart"))
    tab.evaluate("fetch('/api/order', {method: 'POST', body: '{}'})")


def close_chrome(kit):
    for p in kit.h.ctx.pages:
        p.close()


def on_hold(kit, steps):
    """Шаги человека: [(когда, что сделать)] по порядку, в потоке браузера."""
    orig, left = kit.h.hold, list(steps)

    def hold(ms):
        orig(ms)
        if left and left[0][0]():
            left.pop(0)[1]()
    kit.h.hold = hold


@pytest.mark.parametrize("how", ["paid", "button"])
def test_goes_on_after_payment(kit, shop, how):
    shop.add_coin(1)
    stage = lambda: kit.state.get("stage")
    seen = {}

    def pay():
        seen["first"] = kit.state.snapshot()
        shop.add_coin(2)
        order(kit) if how == "paid" else kit.h.commands.put(("go_on", []))

    def second():
        seen["second"] = kit.state.snapshot()
        seen["front"] = [p.url for p in kit.h.ctx.pages if is_cart(p)]
        close_chrome(kit)
    is_cart = lambda p: p.url.endswith("/en/cart")
    on_hold(kit, [(lambda: stage() == "checkout" and bool(kit.h.cart.count), pay),
                  (lambda: stage() == "checkout" and bool(kit.h.done), second)])
    day(kit, "--top", "5", "--after-first-minutes", "0.03")
    assert [c["id"] for c in seen["first"]["added"]] == [1] and seen["first"]["can_go_on"]
    assert [c["id"] for c in seen["second"]["added"]] == [2]
    assert [c["id"] for c in seen["second"]["done"]] == [1]
    assert "Показать корзину" in seen["second"]["message"]
    assert shop.count("POST /api/cart/add/1") == 1            # купленное второй раз не берёт
    assert [c["id"] for c in seen["second"]["found"]] == [1, 2]
    assert len(seen["front"]) == 1                            # вкладку с оплатой не тронул


@pytest.mark.parametrize("mode, expect, minutes", [("one", [3], "0.05"), ("best", [3], "0.05"),
                                                   ("many", [2, 3], "0.2")])     # две монеты: медленному компьютеру
def test_next_order_keeps_the_one_branch(kit, shop, mode, expect, minutes):
    """«Один на всё» значит и после оплаты: монету, которая есть только в другом филиале, не берём."""
    shop.add_coin(1, branches={"Astana": 5})
    stage, seen = lambda: kit.state.get("stage"), {}

    def pay():
        shop.add_coin(2, branches={"Almaty": 5}).add_coin(3, branches={"Astana": 5})
        order(kit)

    def second():
        seen["added"] = sorted(c["id"] for c in kit.state.get("added"))
        close_chrome(kit)
    on_hold(kit, [(lambda: stage() == "checkout" and bool(kit.h.cart.count), pay),
                  (lambda: stage() == "checkout" and bool(kit.h.done), second)])
    day(kit, "--top", "5", "--branch-mode", mode, "--after-first-minutes", minutes)
    assert seen["added"] == expect


def test_payment_tab_is_never_taken_over(kit, shop):
    """Человек платит прямо во вкладке бота: для второй монеты бот берёт новую."""
    shop.add_coin(1)
    stage, tab, seen = lambda: kit.state.get("stage"), kit.h.page, {}

    def pay():
        tab.goto(shop.url + "/en/pay-here")
        shop.add_coin(2)
        kit.h.commands.put(("go_on", []))

    def second():
        seen["url"] = tab.url
        close_chrome(kit)
    on_hold(kit, [(lambda: stage() == "checkout", pay),
                  (lambda: stage() == "checkout" and bool(kit.h.done), second)])
    day(kit, "--top", "5", "--after-first-minutes", "0.03")
    assert seen["url"].endswith("/en/pay-here") and len(shop.cart) == 2


def test_goes_on_when_the_reserve_is_over(kit, shop, monkeypatch):
    shop.add_coin(1)
    monkeypatch.setattr(hunt_mod, "RESERVE", timedelta(minutes=-2))
    monkeypatch.setattr(shop_page, "RESERVE", timedelta(minutes=-2))
    on_hold(kit, [(lambda: kit.state.get("stage") == "searching" and bool(kit.h.done), lambda: close_chrome(kit))])
    day(kit, "--top", "5", "--after-first-minutes", "0.03")
    assert len(shop.cart) == 1


def test_everything_collected_means_no_more_search(kit, shop):
    shop.add_coin(1)
    kit.login().run("--top", "1", "--keep-on")
    assert kit.go_on is False


def test_stop_after_payment_keeps_chrome(kit, shop):
    shop.add_coin(1)
    stage, seen = lambda: kit.state.get("stage"), {}

    def after():
        seen.update(kit.state.snapshot())
        close_chrome(kit)
    put = lambda cmd: lambda: kit.h.commands.put((cmd, []))
    on_hold(kit, [(lambda: stage() == "checkout", put("go_on")),
                  (lambda: stage() == "searching" and bool(kit.h.done), put("stop")),
                  (lambda: stage() == "checkout", after)])
    day(kit, "--top", "5", "--after-first-minutes", "0.03")
    assert seen["message"] == "Поиск закончен" and not seen["can_go_on"]


def test_failed_coin_is_tried_again_later(kit, shop, monkeypatch):
    monkeypatch.setattr(hunt_mod, "TRY_AGAIN_S", 1)
    shop.add_coin(1).add_mode = "error"
    kit.on_pump(lambda: bool(kit.h.failed), lambda: setattr(shop, "add_mode", "ok"))
    kit.later(25, "stop")
    kit.login().run("--top", "1")
    assert cart(shop) == [(1, "Astana branch")] and not kit.h.failed


# ------------------------------------------------------------ жалобы от 23 и 25 декабря

def test_goes_straight_to_the_cart_when_nothing_else_is_there(kit, shop):
    """Время на оплату идёт, поэтому без лишнего ожидания: взял, что есть, и открыл корзину."""
    shop.add_coin(1).add_coin(2, quantity=0)
    t = time.time()
    kit.login().run("--top", "5")
    assert cart(shop) == [(1, "Astana branch")] and kit.paid is True
    assert time.time() - t < 12


@pytest.fixture
def said(monkeypatch):
    """Уведомления, которые увидел человек."""
    texts = []
    monkeypatch.setattr(hunt_mod, "notify", lambda title, text: texts.append(f"{title}. {text}"))
    return texts


def test_cart_cleaned_by_the_site_is_filled_again(kit, shop, said):
    """Сайт сам убрал монеты: заказа не было. Бот говорит об этом и кладёт их снова."""
    shop.add_coin(1)
    stage, seen = lambda: kit.state.get("stage"), {}

    def after():
        seen.update(kit.state.snapshot())
        close_chrome(kit)
    on_hold(kit, [(lambda: stage() == "checkout" and bool(kit.h.cart.count), shop.cart.clear),
                  (lambda: kit.h.lost == 1 and stage() == "checkout", after)])
    day(kit)
    assert cart(shop) == [(1, "Astana branch")] and shop.count("POST /api/cart/add/1") == 2
    assert [c["id"] for c in seen["added"]] == [1] and seen["done"] == []
    assert any("Сайт сам убрал монеты из корзины. Кладу их снова" in x for x in said)


def test_paid_order_is_not_taken_for_a_cleaned_cart(kit, shop):
    shop.add_coin(1)
    on_hold(kit, [(lambda: kit.state.get("stage") == "checkout" and bool(kit.h.cart.count), lambda: order(kit)),
                  (lambda: kit.state.get("stage") == "searching" and bool(kit.h.done), lambda: close_chrome(kit))])
    day(kit)
    assert shop.count("POST /api/cart/add/1") == 1 and kit.h.lost == 0


def test_captcha_calls_the_person_and_coin_gets_into_the_cart(kit, shop, said):
    shop.add_coin(1).add_mode = "captcha"
    click = lambda: kit.h.page.frame_locator("iframe[src*='size=normal']").locator("#recaptcha-anchor").click()
    kit.on_pump(lambda: kit.state.get("captcha"), click)
    kit.login().run()
    assert cart(shop) == [(1, "Astana branch")] and kit.state.get("captcha") is False
    assert f"kazcoins: нужна ваша помощь. {hunt_mod.CAPTCHA_TEXT}" in said
    assert shop.count("GET /en/catalog/1") == 1


def test_stop_button_works_while_captcha_is_on_screen(kit, shop):
    shop.add_coin(1).add_mode = "captcha"
    kit.on_pump(lambda: kit.state.get("captcha"), lambda: kit.h.commands.put(("stop", [])))
    with pytest.raises(StopHunt):
        kit.login().run()
    assert shop.cart == [] and kit.state.get("captcha") is False


def test_site_renewing_the_login_is_not_a_lost_login(kit, shop, said):
    """Отказ 401 сайт исправляет сам. Раньше бот в этот момент говорил «Вход истёк» и уводил страницу."""
    shop.add_coin(1).renews = True
    shop.renew_s = 1.5
    kit.login()
    shop.session = 9
    kit.run()
    assert cart(shop) == [(1, "Astana branch")]
    assert said and not any("Вход истёк" in x for x in said)


def test_shows_until_when_the_login_works_and_warns_before_the_start(kit, shop, monkeypatch):
    kit.h.ctx.add_cookies([{"name": "access_token", "value": "1", "url": shop.url, "expires": time.time() + 600}])
    kit.h._login_checked = 0
    assert kit.h.logged_in() and kit.state.get("login") is True
    left = (kit.h.login_until - now_almaty()).total_seconds()
    assert 590 < left <= 600 and kit.state.get("login_until") == kit.h.login_until.isoformat()
    kit.h._preflight(5, True, sniper.parse_args(FAST))
    assert "Вход закончится" in kit.state.get("problem")


def test_fresh_login_by_request(kit, shop):
    kit.login()
    kit.h.commands.put(("login", []))

    def enter():
        kit.h.page.goto(shop.url + "/en/login?ok=1")
        shop.add_coin(1)
    kit.on_pump(lambda: kit.h.page.url.endswith("/en/login"), enter)
    kit.run()
    assert shop.session == 2 and cart(shop) == [(1, "Astana branch")]


def test_says_why_nothing_is_taken(kit, shop):
    shop.add_coin(1, quantity=0)
    seen = []
    kit.on_pump(lambda: "нет в наличии" in kit.state.get("message"),
                lambda: (seen.append(kit.state.get("message")), kit.h.commands.put(("stop", []))))
    kit.later(15, "stop")
    with pytest.raises(StopHunt):
        kit.login().run("--pick", "1:2")
    assert seen == ["Отмеченных монет сейчас нет в наличии. Проверяю дальше"]


def test_slow_answers_do_not_delay_the_first_look(kit, shop, monkeypatch):
    """Анонсы и часы работы сайт может отдавать долго. Каталог их не ждёт."""
    shop.add_coin(1)
    slow = lambda answer: lambda: (time.sleep(4), answer)[1]
    monkeypatch.setattr(hunt_mod.api, "soon_on_sale_ids", slow(set()))
    kit.h.is_open = True
    monkeypatch.setattr(kit.h, "_reset", lambda real=kit.h._reset: (real(), setattr(kit.h, "is_open", True)))
    monkeypatch.setattr(hunt_mod.api, "working_hours", slow({"status": True, "close_time": "23:59:00"}))
    t = time.time()
    kit.on_pump(lambda: bool(kit.state.get("found")), lambda: t_found.append(time.time() - t))
    t_found = []
    kit.login().run()
    assert t_found and t_found[0] < 3 and cart(shop) == [(1, "Astana branch")]


def test_announcement_of_the_closed_shop(kit, shop):
    shop.open, shop.notice = False, "<p><b>Магазин не работает с&nbsp;28 декабря.</b></p>"
    kit.h._look_hours()
    assert kit.state.get("notice") == "Магазин не работает с 28 декабря."
    shop.open = True
    kit.h._look_hours()
    assert kit.state.get("notice") == ""


def test_cart_cleaned_while_searching_for_more(kit, shop, said):
    shop.add_coin(1)
    kit.on_pump(lambda: kit.h.has_cart and bool(kit.h.cart.count), shop.cart.clear)
    kit.on_pump(lambda: kit.h.lost == 1, lambda: shop.add_coin(2))
    kit.on_pump(lambda: kit.h.has_cart and not shop.cart, lambda: kit.h.page.evaluate("fetch('/api/cart/v2')"))
    kit.login().run("--top", "2", "--after-first-minutes", "10")
    assert sorted(c["coin"] for c in shop.cart) == [1, 2] and shop.count("POST /api/cart/add/1") == 2
    assert any("корзина опустела" in x for x in said)


def test_lost_login_with_a_full_cart(kit, shop, said):
    """Вход истёк, когда монета уже в корзине: зовём войти, лишних вкладок не открываем, потом показываем корзину."""
    shop.add_coin(1)
    stage, tabs = lambda: kit.state.get("stage"), []

    def lose():
        shop.session += 5
        shop.cart.clear()

    def enter():
        tabs.append(len(kit.h.ctx.pages))
        kit.h._look_again_at = 0
        kit.login()

    def after():
        tabs.append(len(kit.h.ctx.pages))
        close_chrome(kit)
    on_hold(kit, [(lambda: stage() == "checkout" and bool(kit.h.cart.count), lose),
                  (lambda: "Вход истёк" in kit.state.get("problem"), enter),
                  (lambda: kit.h.lost == 1 and stage() == "checkout", after)])
    day(kit)
    assert cart(shop) == [(1, "Astana branch")] and max(tabs) <= 4
    assert any("Вход истёк" in x for x in said)


def test_collecting_is_limited_when_the_cart_waits_for_payment(kit, shop, monkeypatch):
    """Монет много, а человек просил сразу к оплате: бот не тратит на сбор всё время корзины."""
    monkeypatch.setattr(hunt_mod, "COLLECT_MIN", 0.05)
    for i in range(1, 13):
        shop.add_coin(i)
    kit.login().run("--top", "12")
    assert 1 <= len(shop.cart) < 12 and kit.paid is True
    assert kit.state.get("search_until") is None
