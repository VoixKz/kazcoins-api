"""Охота: открыть Chrome, дождаться входа и старта, искать, собрать корзину."""

from __future__ import annotations

import queue
import random
import time
from datetime import datetime, timedelta

from . import api, shop_page
from .osutil import KeepAwake, find_browser, log, notify
from .schedule import describe_start, next_start, now_almaty
from .selection import Filter, pick
from .shop_page import RESERVE, CartWatch, add_to_cart, is_checkout_url

MAX_TRIES = 3
CHECKOUT_PATH = "/en/checkout"

LOGIN_TEXT = "Войдите через ЭЦП в окне Chrome"


class StopHunt(Exception):
    """Пользователь остановил бота."""


class GoCheckout(Exception):
    """Пора к оплате. by_user: человек сам открыл корзину."""

    def __init__(self, by_user: bool = False):
        self.by_user = by_user


class BrowserGone(Exception):
    """Окно Chrome закрыто."""


class CannotOpen(Exception):
    """Chrome не открылся. Текст исключения показывается человеку."""


def make_filter(o) -> Filter:
    return Filter(rare_only=o.rare_only, max_age_days=o.max_age_days, watch=tuple(o.watch),
                  watch_id=o.watch_id, include_app_only=o.include_app_only)


def coin_card(c: dict) -> dict:
    return {k: c.get(k) for k in ("id", "name", "prod_date", "price", "quantity")}


class Hunt:
    def __init__(self, playwright, state, commands: queue.Queue | None = None,
                 headless: bool = False):
        self.pw = playwright
        self.state = state
        self.commands = commands or queue.Queue()
        self.headless = headless
        self.awake = KeepAwake()
        self.ctx = None
        self.page = None
        self._bad_token = None
        self._login_checked = 0.0
        self._login = False
        self._told_login: bool | None = None     # о каком состоянии входа человек уже знает
        self._reset()

    def _reset(self):
        self.added: list[dict] = []
        self.failed: dict[int, dict] = {}
        self.tries: dict[int, int] = {}
        self.closed: set[int] = set()       # больше не пробуем
        self.unsure = False
        self.branch: str | None = None
        self.search_until: datetime | None = None
        self.cart_tabs: dict = {}           # вкладка -> адрес, который открыл сам сайт

    @property
    def has_cart(self) -> bool:
        return bool(self.added) or self.unsure

    # ------------------------------------------------------------ браузер

    def open(self, profile: str, channel: str = "chrome"):
        self.state.update(stage="opening", message="Открываю Chrome", profile=profile, channel=channel)
        if channel in ("chrome", "msedge") and not find_browser(channel):
            name = "Microsoft Edge" if channel == "msedge" else "Google Chrome"
            raise CannotOpen(f"Не найден {name}. Установите его и откройте программу снова")
        args = ["--start-maximized"]
        if "//127.0.0.1" in api.SITE:
            args.append("--no-proxy-server")         # учебный магазин
        log("открываю Chrome, профиль:", profile)
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(
                user_data_dir=profile, channel=channel or None, headless=self.headless,
                args=args, no_viewport=True)
        except Exception as e:
            text = str(e)
            log("Chrome не открылся:", text.splitlines()[0] if text else type(e).__name__)
            if any(k in text for k in ("ProcessSingleton", "existing browser session",
                                       "already in use", "already running")):
                raise CannotOpen("Осталось открытым окно Chrome от прошлого запуска. Если в нём "
                                 "нет неоплаченной корзины, закройте его") from e
            raise CannotOpen("Chrome не открылся. Подробности в логе") from e
        self.cart = CartWatch(self.ctx)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        try:
            self.page.goto(f"{api.SITE}/en", wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log("сайт пока не открылся в Chrome:", type(e).__name__)

    def close(self):
        self.awake.off()
        if self.ctx:
            try:
                self.ctx.close()
            except Exception:
                pass

    def _pages(self) -> list:
        return [p for p in self.ctx.pages if not p.is_closed()]

    def _work_page(self):
        """Вкладка бота. Вкладку с корзиной бот никогда не уводит."""
        if self.page.is_closed() or self.page in self.cart_tabs or is_checkout_url(self.page.url):
            self.page = self.ctx.new_page()
        return self.page

    # ------------------------------------------------------------ ожидание

    def hold(self, ms: int):
        """Ждёт, не прерываясь по командам."""
        end = time.time() + ms / 1000
        while True:
            pages = self._pages()
            if not pages:
                raise BrowserGone
            page = self.page if self.page in pages else pages[0]
            try:
                page.wait_for_timeout(max(1, min(ms, (end - time.time()) * 1000)))
            except Exception:
                if page in self._pages():
                    raise BrowserGone from None
            if time.time() >= end:
                return

    def pump(self, ms: int):
        """Ждёт, выполняя команды пульта и следя, не пошёл ли человек платить."""
        end = time.time() + ms / 1000
        while True:
            self.hold(int(max(1, min(200, (end - time.time()) * 1000))))
            self._commands()
            if self.has_cart:
                for p in self._pages():
                    if is_checkout_url(p.url) and self.cart_tabs.get(p) != p.url:
                        raise GoCheckout(by_user=True)
            if time.time() >= end:
                return

    def _commands(self):
        while True:
            try:
                cmd, _ = self.commands.get_nowait()
            except queue.Empty:
                return
            if cmd == "stop":
                raise StopHunt
            if cmd == "checkout" and self.has_cart:
                raise GoCheckout

    # ------------------------------------------------------------ вход

    def logged_in(self) -> bool:
        """Не чаще раза в секунду. Истёкшие куки браузер сам не отдаёт."""
        if time.time() - self._login_checked < 1:
            return self._login
        self._login_checked = time.time()
        self.cart.refresh()
        tokens = {c["name"]: c["value"] for c in self.ctx.cookies(api.SITE)
                  if c["name"] in ("access_token", "refresh_token") and c.get("value")}
        token = tuple(sorted(tokens.items())) or None
        if self.cart.authorized is False:
            self._bad_token = token          # сайт отверг этот вход, ждём нового
        elif self.cart.authorized:
            self._bad_token = None
        self.cart.authorized = None
        self._login = token is not None and token != self._bad_token
        self.state.update(login=self._login)
        return self._login

    def _login_rejected(self):
        self.cart.authorized = False
        self._login_checked = 0

    def _ask_login(self) -> bool:
        """Сообщает о смене состояния входа. Возвращает текущее."""
        now, was = self.logged_in(), self._told_login
        if now != was:
            self._told_login = now
            if now:
                log("вход выполнен")
                self.state.update(message="")
            else:
                text = LOGIN_TEXT if was is None else "Вход истёк. " + LOGIN_TEXT
                self.state.update(message=text)
                notify("kazcoins", text)
        return now

    # ------------------------------------------------------------ этапы

    def idle(self) -> list[str]:
        """Chrome открыт, ждём команду начать. Возвращает её настройки."""
        login = None
        after_run = self.state.get("stage") == "finished"     # итог прошлого запуска не стираем
        while True:
            if (now := self.logged_in()) != login:
                login = self._told_login = now
                self.state.update(stage="ready" if now else "login", message=LOGIN_TEXT if not now
                                  else self.state.get("message") if after_run else "")
                after_run = False
                log("вход выполнен" if now else LOGIN_TEXT)
            self.hold(200)
            try:
                cmd, args = self.commands.get_nowait()
            except queue.Empty:
                continue
            if cmd == "stop":
                raise StopHunt
            if cmd == "start":
                return args

    def run(self, o):
        """Один запуск от ожидания старта до корзины."""
        self._reset()
        self.state.reset()
        self.state.update(busy=True)
        now = now_almaty()
        target, kind = (now, "now") if o.no_wait else next_start(now, o.at, o.max_minutes)
        text = "Начинаю сразу" if o.no_wait else describe_start(now, target, kind)
        self.state.update(start_at=target.isoformat(), start_text=text)
        log(text)
        self.awake.on()
        open_cart = True
        try:
            self._wait_start(o, target)
            self._search(o)
        except GoCheckout as e:
            open_cart = not e.by_user
        except StopHunt:
            if not self.has_cart:
                raise
            log("поиск остановлен, Chrome с корзиной остаётся открытым")
            open_cart = False
        finally:
            self.awake.off()
        self.state.update(search_until=None, captcha=False)
        if self.has_cart:
            self._checkout(open_cart)
        else:
            self.state.update(stage="finished", busy=False,
                              message="Поиск закончен, ничего не поймали")
            notify("kazcoins", "Поиск закончен, ничего не поймали")

    def _wait_start(self, o, target: datetime):
        warmed = o.skip_preflight
        if not self._login:
            self._told_login = None              # напоминаем о входе при каждом запуске
        while True:
            left = (target - now_almaty()).total_seconds()
            login = self._ask_login()
            self.state.update(stage="waiting" if login else "login")
            if not warmed and left <= o.preflight_sec:
                warmed = True
                self._preflight(left, login)
                continue
            if left <= 0:
                return
            self.pump(int(max(5, min(200, left * 1000))))

    def _preflight(self, left: float, login: bool):
        log("проверка перед стартом")
        problems = []
        try:
            t0 = time.time()
            coins = api.catalogue()
            in_stock = sum((c.get("quantity") or 0) > 0 for c in coins)
            log(f"каталог отвечает: {len(coins)} монет за {(time.time() - t0) * 1000:.0f} мс, "
                f"в наличии {in_stock}")
        except Exception as e:
            log("каталог не отвечает:", e)
            problems.append(self._explain_network())
        # Страницу трогаем, только если вход есть: иначе можно сбить человеку сам вход.
        if login and left > 40:
            try:
                self._work_page().goto(f"{api.SITE}/en/catalog",
                                       wait_until="domcontentloaded", timeout=20000)
                if "shop_disabled" in self.page.url:
                    problems.append("Банк временно отключил магазин. Проверьте новости на сайте")
                self.hold(1500)              # сайт успевает продлить или сбросить вход
                self._login_checked = 0
                login = self.logged_in()
            except BrowserGone:
                raise
            except Exception as e:
                problems.append("Страница магазина не открылась в Chrome")
                log("страница магазина не открылась:", type(e).__name__)
        if not login:
            problems.append(LOGIN_TEXT)
        self.state.update(problem=problems[0] if problems else "")
        if problems:
            notify("kazcoins: есть проблема", "; ".join(problems))
        elif left > 0:
            notify("kazcoins", "Всё готово к старту")

    @staticmethod
    def _explain_network() -> str:
        return {"ok": "", "offline": "Нет подключения к интернету"}.get(
            api.diagnose(),
            "Сайт магазина сейчас недоступен. Интернет у вас работает. Продолжаю проверять")

    def _search(self, o):
        flt = make_filter(o)
        soon = api.soon_on_sale_ids()
        deadline = now_almaty() + timedelta(minutes=o.max_minutes)
        hours_at = 0.0
        errors = 0
        announced: set[int] = set()
        log(f"ищу: проверяю каталог каждые {o.interval_ms} мс, не дольше {o.max_minutes} мин")

        while now_almaty() < deadline:
            if self.search_until and now_almaty() >= self.search_until:
                log("время на поиск остальных монет вышло")
                return
            login = self._ask_login()
            self.state.update(stage="searching")

            if time.time() - hours_at > 30:
                hours_at = time.time()
                hours = api.working_hours()
                is_open = bool(hours and hours.get("status"))
                if hours is not None and login:
                    self.state.update(message="" if is_open else
                                      "Магазин сейчас закрыт. Продолжаю ждать")
                log("магазин открыт, ищу" if is_open else "магазин закрыт или не отвечает, жду")
                soon = api.soon_on_sale_ids() or soon

            try:
                coins = api.catalogue()
                errors = 0
                self.state.update(problem="")
            except Exception as e:
                errors += 1
                log("каталог не ответил:", e)
                if errors == 3:
                    self.state.update(problem=self._explain_network())
                self.pump(2000)
                continue

            # Монета закончилась и появилась снова: попытки начинаются заново.
            for c in coins:
                cid = c.get("id")
                if cid in self.failed and self.failed[cid]["again"] and not c.get("quantity"):
                    self.closed.discard(cid)
                    self.tries.pop(cid, None)

            found = pick(coins, flt, now_almaty().date(), soon,
                         o.top - len(self.added), exclude=self.closed)
            fresh = [c for c in found if c["id"] not in announced]
            if fresh:
                announced.update(c["id"] for c in fresh)
                for c in fresh:
                    log(f"НАЙДЕНА #{c['id']} {c.get('name')}, выпуск {c.get('prod_date')}, "
                        f"в наличии {c.get('quantity')}, цена {c.get('price')}")
                self.state.update(found=self.state.get("found") + [coin_card(c) for c in fresh])
                notify("kazcoins: нашлась монета", ", ".join(str(c.get("name")) for c in fresh))

            for c in found:
                if not self.logged_in():
                    break
                self._try(c, o)
            if len(self.added) >= o.top:
                log(f"собраны все монеты: {len(self.added)}")
                return
            self.pump(int(max(300, o.interval_ms * random.uniform(1.0, 1.3))))
        log("время поиска вышло")

    def _try(self, coin: dict, o):
        cid = coin["id"]
        name = coin.get("name") or f"#{cid}"
        self.state.update(stage="adding")
        branch = o.branch or (self.branch if o.branch_mode == "one" else None)
        r = add_to_cart(self._work_page(), coin, o.qty == "max", branch, self.pump, self.hold,
                        self.cart, on_captcha=lambda on: self.state.update(captcha=on))

        if r.status == "added":
            self.closed.add(cid)
            self.failed.pop(cid, None)
            self.added.append({**coin_card(coin), "qty": r.qty, "branch": r.branch})
            if o.branch_mode == "one" and not o.branch and not self.branch:
                self.branch = r.branch
                log(f"дальше все монеты беру в филиале «{r.branch}»")
            log(f"В КОРЗИНЕ: {name} ×{r.qty}, филиал «{r.branch}»")
            self._cart_started(o)
            notify("kazcoins: монета в корзине",
                   f"{name} ×{r.qty}, {r.branch}. На оплату около 15 минут")
        elif r.status == "unsure":
            self.closed.add(cid)
            self.unsure = True
            self._fail(coin, r.reason, again=False)
            self._cart_started(o)
            notify("kazcoins: проверьте корзину", f"{name}: сайт не ответил, попала ли монета в корзину")
        elif r.status == "login":
            self._login_rejected()
            log(f"{name}: {r.reason}")
        else:
            self.tries[cid] = self.tries.get(cid, 0) + 1
            log(f"{name}: {r.reason} (попытка {self.tries[cid]} из {MAX_TRIES})")
            if r.status == "never" or self.tries[cid] >= MAX_TRIES:
                self.closed.add(cid)
                self._fail(coin, r.reason, again=r.status == "retry")
                if "кнопк" in r.reason:
                    notify("kazcoins", f"Не нашёл кнопку «В корзину» у монеты #{cid}. "
                                       "Добавьте её вручную, я ищу дальше")
        self.state.update(added=self.added, failed=list(self.failed.values()),
                          branch=self.branch or o.branch, unsure=self.unsure)

    def _fail(self, coin: dict, reason: str, again: bool):
        self.failed[coin["id"]] = {**coin_card(coin), "reason": reason, "again": again}

    def _cart_started(self, o):
        """Корзина больше не пустая: запоминаем вкладки, таймер и время на остальные монеты."""
        for p in self._pages():
            if is_checkout_url(p.url):
                self.cart_tabs[p] = p.url
        if self.state.get("cart_until") is None:
            self.state.update(cart_until=(now_almaty() + RESERVE).isoformat())
        if self.search_until is None and o.after_first_minutes > 0:
            self.search_until = now_almaty() + timedelta(minutes=o.after_first_minutes)
            self.state.update(search_until=self.search_until.isoformat())

    def _checkout(self, open_cart: bool):
        """Дальше платит человек. Бот только ждёт, пока он закроет Chrome."""
        if open_cart:
            self._show_cart()
        n = len(self.added)
        self.state.update(stage="checkout", problem="",
                          message="Оплатите заказ в окне Chrome" if n else "Проверьте корзину в Chrome")
        log(f"поиск закончен, монет в корзине: {n}. Бот больше не трогает Chrome")
        if open_cart:
            notify("kazcoins: пора платить", f"Монет в корзине: {n}. На оплату около 15 минут")
        try:
            while True:
                self.hold(300)
                self.cart.refresh()
                if self.cart.reserved_until:
                    self.state.update(cart_until=self.cart.reserved_until.isoformat())
                try:
                    cmd, _ = self.commands.get_nowait()
                except queue.Empty:
                    continue
                if cmd == "checkout":
                    self._show_cart()
        except BrowserGone:
            self.state.update(stage="finished", message="Окно Chrome закрыто, работа закончена")
            raise

    def _show_cart(self):
        tab = next((p for p in self._pages() if is_checkout_url(p.url)), None)
        try:
            if tab is None:
                tab = self.ctx.new_page()
                resp = tab.goto(api.SITE + CHECKOUT_PATH, wait_until="domcontentloaded", timeout=20000)
                if resp is not None and resp.status >= 400:
                    log("не нашёл страницу корзины, откройте корзину на сайте сами")
            tab.bring_to_front()
        except Exception as e:
            log("корзина не открылась, откройте её на сайте сами:", type(e).__name__)
