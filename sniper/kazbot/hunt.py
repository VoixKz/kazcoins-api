"""Охота: открыть Chrome, дождаться входа и старта, искать, собрать корзину."""

from __future__ import annotations

import queue
import random
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta

from . import api, plan, shop_page
from .osutil import KeepAwake, dead_proxy, find_browser, log, notify, raise_browser
from .schedule import (clock_error, day_time, describe_start, from_computer, minutes_between, next_start, notice,
                       now_almaty, shop_start)
from .selection import Filter, pick
from .shop_page import (NO_CHECK, PAGE_FAILED, RESERVE, SHOP_CLOSED, CartWatch, add_to_cart, is_checkout_url,
                        is_login_url)

MAX_TRIES = 3
ASK_AGAIN_S = 30            # не чаще спрашиваем сайт об одной и той же монете
ASK_WAIT_S = 8              # дольше ответов о филиалах не ждём
STOCK_OLD_S = 300           # остатки по филиалам устаревают и без изменений в каталоге
TRY_AGAIN_S = 120           # после трёх неудач монету пробуем снова через это время
RUSH_S = 600                # первые минуты каталог проверяем часто, потом реже
CALM_MS = 5000
HOURS_S = 30                # как часто узнавать, открыт ли магазин
HOURS_WAIT_S = 20           # то же, пока магазин закрыт: он может открыться раньше
SLOW_S = 3                  # сайт думает дольше: говорим об этом человеку
RENEW_LEAVE_S = 5           # столько даём сайту продлить вход, прежде чем открыть другую страницу
LOGIN_SPARE_S = 1800        # вход должен действовать хотя бы столько после открытия магазина
CAPTCHA_WITH_CART_S = 120   # капчу ждём недолго, если в корзине уже что-то лежит и время идёт
LOOK_AGAIN_S = 10           # не чаще перепроверяем корзину, которая будто бы опустела
COLLECT_MIN = 5             # дольше остальные монеты не собираем, если человек просил сразу к оплате
MAX_LOST = 2                # столько раз за запуск собираем заново корзину, которую очистил сайт
CART_PATH = "/en/cart"
LOGIN_PATH = "/en/login"

LOGIN_TEXT = "Войдите через ЭЦП в окне Chrome"
CAPTCHA_TEXT = "Поставьте галочку «Я не робот» в окне Chrome"
CLEANED = "Сайт сам убрал монеты из корзины. "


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
                  watch_id=o.watch_id, include_app_only=o.include_app_only,
                  max_circulation=o.max_circulation, ids=frozenset(o.pick))


def coin_card(c: dict) -> dict:
    return {k: c.get(k) for k in ("id", "name", "prod_date", "price", "quantity", "circulation")}


def names(coins: list[dict]) -> str:
    text = ", ".join(str(c.get("name")) for c in coins[:3])
    return text + (f" и ещё {len(coins) - 3}" if len(coins) > 3 else "")


class Hunt:
    page_problem = ""           # почему Chrome не открывает магазин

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
        self._parked: str | None = None          # где бот оставил свою вкладку перед оплатой
        self._told_login: bool | None = None     # о каком состоянии входа человек уже знает
        self.login_until: datetime | None = None    # сайт держит вход один час
        self._want_login = False                 # человек нажал «Войти заново»
        self._pool = ThreadPoolExecutor(3)
        self._jobs: dict[str, Future] = {}       # вопросы сайту, на которые ещё нет ответа
        self._reset()

    def _reset(self):
        self.done: list[dict] = []          # монеты из прошлых корзин этого запуска
        self.no_money = False
        self.timer: datetime | None = None  # когда остановиться по таймеру от запуска
        self.deadline: datetime | None = None
        self.by_shop = False                # работаем, пока открыт магазин, а не до deadline
        self.is_open: bool | None = None
        self.was_open = False
        self.closes: datetime | None = None
        self.hours_at = self.hours_ok = 0.0
        self.page_problem = ""
        self.lost = 0                       # сколько раз сайт сам очистил корзину
        self._look_again_at = 0.0
        self.closed: set[int] = set()       # больше не пробуем
        self.again_at: dict[int, float] = {}    # из них эти попробуем снова в указанное время
        self.spent = 0                      # на сколько тенге монет набрано за запуск
        self.stock: dict[int, dict[str, int]] = {}
        self._asked: dict[int, tuple] = {}  # о чём спрашивали сайт: (когда, остаток)
        self.announced: set[int] = set()    # о каких найденных уже сказали
        # Филиал выбирается один раз за запуск: «один на всё» значит и для заказов после оплаты.
        self.branch: str | None = None      # главный филиал
        self.used: list[str] = []           # филиалы, из которых монеты уже брали
        self.blind = False                  # расчёт по филиалам не помог, держимся филиала со страницы
        self._new_cart()

    def _new_cart(self):
        self.added: list[dict] = []
        self.failed: dict[int, dict] = {}
        self.tries: dict[int, int] = {}
        self.unsure = False
        self._told_plan = ""
        self._left: dict[int, str] = {}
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
        elif proxy := dead_proxy():
            log(f"прокси {proxy} из настроек Mac не отвечает, Chrome откроется без него")
            args.append("--no-proxy-server")
        log("открываю Chrome, профиль:", profile)
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(
                user_data_dir=profile, channel=channel or None, headless=self.headless,
                args=args, no_viewport=True,
                chromium_sandbox=True)       # иначе Chrome пишет, что его безопасность нарушена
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
        self._open_site()

    def _open_site(self):
        """Главная страница магазина. Без неё не войти."""
        problem = ""
        try:
            self.page.goto(f"{api.SITE}/en", wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log("сайт не открылся в Chrome:", type(e).__name__)
            problem = PAGE_FAILED if api.diagnose() == "ok" else self._explain_network()
        self.page_problem = problem
        self.state.update(problem=problem)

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
        """Вкладка бота. Вкладку, где человек платит, бот никогда не уводит."""
        end = time.time() + RENEW_LEAVE_S
        while self.cart.renewing and time.time() < end:
            self.hold(50)                    # уйти со страницы сейчас значит потерять вход
        p = self.page
        if p.is_closed() or p in self.cart_tabs or is_checkout_url(p.url) \
                or (self._parked is not None and p.url != self._parked):
            self.page = self.ctx.new_page()
        self._parked = None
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
            if cmd == "login":
                self._want_login = True
            if cmd == "checkout" and self.has_cart:
                raise GoCheckout

    # ------------------------------------------------------------ вход

    def logged_in(self) -> bool:
        """Не чаще раза в секунду. Истёкшие куки браузер сам не отдаёт."""
        if time.time() - self._login_checked < 1:
            return self._login
        self._login_checked = time.time()
        self.cart.refresh()
        cookies = {c["name"]: c for c in self.ctx.cookies(api.SITE)
                   if c["name"] in ("access_token", "refresh_token") and c.get("value")}
        main = cookies.get("access_token")   # без него сайт считает, что входа нет
        token = tuple(sorted((k, c["value"]) for k, c in cookies.items())) if main else None
        if self.cart.authorized is False or self.cart.denied():
            self._bad_token = token          # сайт отверг этот вход, ждём нового
            self.cart.forget_login()
        elif self.cart.authorized:
            self._bad_token = None
        self.cart.authorized = None
        self._login = token is not None and token != self._bad_token
        ends = main.get("expires", -1) if main and self._login else -1
        self.login_until = from_computer(ends) if ends > 0 else None
        self.state.update(login=self._login, clock=clock_error(),
                          login_until=self.login_until.isoformat() if self.login_until else None)
        return self._login

    def _login_rejected(self):
        self.cart.authorized = False
        self._login_checked = 0

    def _open_login(self):
        """Открывает страницу входа. Старый вход стирает, иначе сайт на неё не пустит."""
        self._want_login = False
        self._login_checked = 0
        try:
            for name in ("access_token", "refresh_token"):
                self.ctx.clear_cookies(name=name)
            self.cart.forget_login()
            self._bad_token = None
            page = next((p for p in self._pages() if is_login_url(p.url)), None) or self._work_page()
            if not is_login_url(page.url):
                page.goto(api.SITE + LOGIN_PATH, wait_until="domcontentloaded", timeout=20000)
            self._show(page)
        except BrowserGone:
            raise
        except Exception as e:
            log("страница входа не открылась:", type(e).__name__)

    def _show(self, page):
        """Выводит Chrome с этой вкладкой поверх других окон."""
        try:
            page.bring_to_front()
        except Exception:
            pass
        if not self.headless:
            raise_browser()

    def _captcha(self, on: bool):
        """Капчу проходит только человек. Бот зовёт его и ничего не трогает."""
        self.state.update(captcha=on)
        if on:
            self._show(self.page)
            notify("kazcoins: нужна ваша помощь", CAPTCHA_TEXT)
        else:
            log("капчи больше нет на экране")

    def _ask_login(self) -> bool:
        """Сообщает о смене состояния входа. Возвращает текущее."""
        if self._want_login and not self.has_cart:
            log("вход заново по просьбе человека")
            self._open_login()
            self._told_login = False
            self.state.update(message=LOGIN_TEXT)
        self._want_login = False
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
                if not self.has_cart:
                    self._open_login()
        return now

    # ------------------------------------------------------------ этапы

    def idle(self) -> list[str]:
        """Chrome открыт, ждём команду начать. Возвращает её настройки."""
        login = None
        after_run = self.state.get("stage") == "finished"     # итог прошлого запуска не стираем
        while True:
            if self._want_login:
                self._open_login()
            if (now := self.logged_in()) != login:
                login = self._told_login = now
                if not now and not self.done and not self.has_cart:
                    self._open_login()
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
            if cmd == "login":
                self._want_login = True
            if cmd == "start":
                return args

    def run(self, o):
        """Один запуск от ожидания старта до корзины."""
        blocked = bool(self.page_problem)
        self._reset()
        self.state.reset()
        self.state.update(busy=True)
        now = now_almaty()
        self.by_shop = o.shop_hours
        if o.timer:                          # идёт с нажатия «Запустить», даже если магазин закрыт
            self.timer = now + timedelta(minutes=o.timer)
            self.state.update(timer_until=self.timer.isoformat(), timer_min=o.timer)
            log(f"таймер на {o.timer} мин, до {self.timer:%H:%M:%S}")
        if self.by_shop:
            target, _, text = shop_start(now, self._look_hours())
        else:
            minutes = minutes_between(o.at, o.until) if o.until else o.max_minutes
            target, kind = (now, "now") if o.no_wait else next_start(now, o.at, minutes)
            text = "Начинаю сразу" if o.no_wait else describe_start(now, target, kind)
            end = day_time(target, o.until) if o.until else None
            if end and end > now:
                self.deadline = end
                self.state.update(until=end.isoformat())
        self.state.update(start_at=target.isoformat(), start_text=text)
        log(text)
        self.awake.on()
        try:
            if blocked:
                self._open_site()
            while self._round(o, target):
                self._next_round()
        finally:
            self.awake.off()
        if not self.has_cart and not self.done:
            text = f"{self._why_over() if self._over() else 'Поиск закончен'}, ничего не поймали"
            self.state.update(stage="finished", busy=False, message=text)
            notify("kazcoins", text)

    # ------------------------------------------------------------ часы работы

    def _look_hours(self) -> dict | None:
        """Спрашивает сайт, открыт ли магазин. Если он молчит, верим прошлому ответу."""
        return self._take_hours(api.working_hours())

    def _take_hours(self, hours: dict | None) -> dict | None:
        self.hours_at = time.time()
        if hours is not None or self.is_open is None:
            self.is_open = api.is_open(hours)
        if hours is not None:
            self.hours_ok = self.hours_at
            self.was_open = self.was_open or self.is_open
            self.closes = day_time(now_almaty(), hours.get("close_time"))
            text = notice(hours)
            if text and text != self.state.get("notice"):
                log("объявление магазина:", text)
            self.state.update(notice=text)
            if self.by_shop:
                later = self.closes and self.closes > now_almaty()      # может работать и дольше своих часов
                self.state.update(until=self.closes.isoformat() if later else None)
        return hours

    def _over(self) -> bool:
        """Время работы вышло. Если магазин закрылся раньше своих часов, ждём: может, откроется."""
        now = now_almaty()
        if self.timer and now >= self.timer:
            return True
        if not self.by_shop:
            return self.deadline is not None and now >= self.deadline
        silent = time.time() - self.hours_ok > 600
        if self.closes is None:
            return self.is_open is False and self.was_open
        return now >= self.closes and (not self.is_open or silent)

    def _why_over(self) -> str:
        if self.timer and now_almaty() >= self.timer:
            return "Время таймера вышло"
        return "Магазин закрылся" if self.by_shop else "Время поиска вышло"

    def _round(self, o, target: datetime) -> bool:
        """От поиска до оплаты. True, если после оплаты надо искать дальше."""
        go_on = o.keep_on
        open_cart = not self.done           # не отвлекаем: прошлый заказ, может быть, ещё оплачивают
        try:
            if not self.done:
                self._wait_start(o, target)
            self._search(o)
        except GoCheckout as e:
            open_cart = not e.by_user
        except StopHunt:
            if not self.has_cart and not self.done:
                raise
            log("поиск остановлен, Chrome остаётся открытым")
            open_cart = go_on = False
        self.state.update(search_until=None, captcha=False)
        if not self.has_cart and not self.done:
            return False
        if not self.has_cart or self.no_money or len(self.done) + len(self.added) >= o.top:
            go_on = False
        return self._checkout(open_cart, go_on)

    def _next_round(self):
        """Прошлая корзина оплачена или её время вышло. Те же монеты второй раз не берём."""
        self.done += self.added
        self._new_cart()
        self.cart.reserved_until = None
        self.state.update(stage="searching", message="", added=[], unsure=False, cart_until=None,
                          can_go_on=False, done=self.done, failed=[])
        log("ищу дальше")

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
                self._preflight(left, login, o)
                continue
            if self.by_shop and left > 0 and time.time() - self.hours_at > HOURS_WAIT_S:
                self._look_hours()
                if self.is_open:
                    log("магазин открылся раньше")
                    return
            if left <= 0 or (self.timer and now_almaty() >= self.timer):
                return
            self.pump(int(max(5, min(200, left * 1000))))

    def _preflight(self, left: float, login: bool, o):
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
                problems.append(PAGE_FAILED)
                log("страница магазина не открылась:", type(e).__name__)
        if not login:
            problems.append(LOGIN_TEXT)
        elif self.login_until and self.login_until < now_almaty() + timedelta(seconds=max(0, left) + LOGIN_SPARE_S):
            problems.append(f"Вход закончится в {self.login_until:%H:%M}: сайт держит его один час. "
                            "Нажмите «Войти заново», пока магазин закрыт")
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

    # ------------------------------------------------------------ расчёт

    def _ask(self, fn, ids: list[int]) -> dict:
        """Пока сайт отвечает, бот слушает команды."""
        return api.ask_all(fn, ids, ASK_WAIT_S, lambda: self.pump(50))

    def _learn(self, coins: list[dict]):
        """Узнаёт, в каких филиалах есть монеты, если ещё не знает или ответ мог устареть."""
        now, ids = time.time(), []
        for c in coins:
            asked, quantity = self._asked.get(c["id"], (0, None))
            same = c["id"] in self.stock and quantity == c.get("quantity")
            if now - asked >= (STOCK_OLD_S if same else ASK_AGAIN_S):
                self._asked[c["id"]] = now, c.get("quantity")
                ids.append(c["id"])
        if ids:
            self.stock |= self._ask(api.branch_stock, ids)
            if not self.stock:
                log("сайт не сказал, в каких филиалах есть монеты. Беру первый доступный")

    def _plan(self, found: list[dict], o) -> plan.Plan:
        if o.branch_mode in plan.BY_STOCK and not o.branch and not self.blind:
            self._learn(found)
        # Потрачено всё: 1 тенге значит «денег нет», а 0 значил бы «сумма не ограничена».
        budget = max(1, o.budget - self.spent) if o.budget else 0
        p = plan.make(found, o.order, self._room(o), o.qty == "max",
                      "one" if o.branch else o.branch_mode, budget, self.cart.limits,
                      {} if self.blind else self.stock, self.used, o.pick)
        text = (f"разных монет {len(p.steps)}, штук {p.pieces}, на {p.cost} ₸, "
                f"филиалы: {', '.join(p.branches)}")
        if p.branches and p.steps and text != self._told_plan:
            self._told_plan = text
            log("расчёт:", text)
        return p

    def _room(self, o) -> int:
        """Сколько ещё разных монет можно взять за этот запуск."""
        return o.top - len(self.done) - len(self.added)

    def _search(self, o):
        flt = make_filter(o)
        soon: set[int] = set()
        if self.deadline is None and not self.by_shop:
            self.deadline = now_almaty() + timedelta(minutes=o.max_minutes)
        was, soon_at = None, 0.0
        self.hours_at = 0.0
        self._jobs.clear()
        rush_end = time.time() + (0 if self.done else RUSH_S)
        errors = misses = 0
        log(f"ищу: проверяю каталог каждые {o.interval_ms} мс, "
            + ("пока магазин открыт" if self.by_shop else f"до {self.deadline:%H:%M}"))

        while not self._over():
            if self.search_until and now_almaty() >= self.search_until:
                log("время на поиск остальных монет вышло")
                return
            login = self._ask_login()
            self._cart_cleaned()
            self.state.update(stage="searching")

            # Всё спрашиваем сразу: в первые минуты после открытия сайт отвечает медленно.
            if not self.is_open or time.time() - self.hours_at > HOURS_S:
                self._later("hours", api.working_hours)
            if time.time() - soon_at > HOURS_S:
                soon_at = time.time()
                self._later("soon", api.soon_on_sale_ids)
            try:
                coins = self._catalogue()
                errors = 0
                self.state.update(problem=self.page_problem)
            except (StopHunt, GoCheckout, BrowserGone):
                raise
            except Exception as e:
                errors += 1
                log("каталог не ответил:", e)
                if errors == 3:
                    self.state.update(problem=self._explain_network())
                if self.has_cart and not o.after_first_minutes and errors > 1:
                    return                   # корзина важнее: на оплату всего 15 минут
                self.pump(1000)
                continue
            if self._ready("hours", wait=self.is_open is None):
                self._take_hours(self._jobs.pop("hours").result())
            if self._ready("soon"):
                soon = self._jobs.pop("soon").result() or soon
            if self.is_open != was:
                was = self.is_open
                log("магазин открыт, ищу" if was else "магазин закрыт, жду")
                if was:
                    rush_end = time.time() + (0 if self.done else RUSH_S)

            # Монета закончилась и появилась снова или прошло время: попытки начинаются заново.
            for c in coins:
                cid = c.get("id")
                if cid in self.again_at and (not c.get("quantity") or time.time() > self.again_at[cid]):
                    del self.again_at[cid]
                    self.closed.discard(cid)
                    self.tries.pop(cid, None)

            fits = pick(coins, flt, now_almaty().date(), soon)
            found = [c for c in fits if c["id"] not in self.closed]
            if login:
                self.state.update(message=self._nothing_to_take(fits, o))
            first = plan.arrange(found, o.order,
                                 lambda c: plan.wanted(c, o.qty == "max", self.cart.limits, o.pick))
            fresh = [c for c in first[:self._room(o)] if c["id"] not in self.announced]
            if fresh:
                self.announced.update(c["id"] for c in fresh)
                for c in fresh:
                    log(f"НАЙДЕНА #{c['id']} {c.get('name')}, выпуск {c.get('prod_date')}, "
                        f"цена {c.get('price')}")
                self.state.update(found=self.state.get("found") + [coin_card(c) for c in fresh])
                notify("kazcoins: нашлась монета", names(fresh))

            p = self._plan(found, o) if found and self.is_open and self.logged_in() else plan.Plan()
            if p.left != self._left:
                self._left = p.left
                self.state.update(left=[{"id": i, "reason": why} for i, why in p.left.items()])
            if self.has_cart and not p.steps and not o.after_first_minutes:
                log("больше сейчас брать нечего, открываю корзину")
                return
            for step in p.steps:
                late = self.search_until and now_almaty() >= self.search_until
                if late or self._over() or not self.logged_in():
                    break
                if not self._try(step, o):
                    misses += 1
                    if self.has_cart and not o.after_first_minutes and misses > 1:
                        return               # страницы не открываются, а время на оплату идёт
                    self.hours_at = 0.0      # магазин закрылся или страница не открылась
                    self.pump(3000)
                    break
                misses = 0
            if self.spent and p.over_budget and not p.steps:
                log("на оставшуюся сумму больше ничего не купить")
                self.no_money = True
                return
            if self._room(o) <= 0:
                log(f"собраны все монеты: {len(self.done) + len(self.added)}")
                return
            pause = o.interval_ms if time.time() < rush_end else max(o.interval_ms, CALM_MS)
            self.pump(int(max(300, pause * random.uniform(1.0, 1.3))))
        log(self._why_over().lower())

    def _later(self, name: str, ask):
        """Спрашивает сайт, не останавливая поиск."""
        if name not in self._jobs:
            self._jobs[name] = self._pool.submit(ask)

    def _ready(self, name: str, wait: bool = False) -> bool:
        while wait and name in self._jobs and not self._jobs[name].done():
            self.pump(30)
        return name in self._jobs and self._jobs[name].done()

    def _catalogue(self) -> list[dict]:
        """Каталог. Пока сайт думает, бот слушает команды."""
        self._later("coins", api.catalogue)
        since, told = time.time(), False
        while not self._ready("coins"):
            self.pump(30)
            if not told and time.time() - since > SLOW_S:
                told = True
                log("сайт отвечает медленно, жду")
                self.state.update(problem="Сайт отвечает медленно, жду ответа")
        return self._jobs.pop("coins").result()

    def _nothing_to_take(self, fits: list[dict], o) -> str:
        """Почему сейчас нечего класть в корзину."""
        if not self.is_open:
            return SHOP_CLOSED + ". Продолжаю ждать"
        if fits or self.has_cart or self.done:
            return ""
        return ("Отмеченных монет" if o.pick else "Подходящих монет") + " сейчас нет в наличии. Проверяю дальше"

    def _cart_cleaned(self) -> bool:
        """Сайт сам убрал монеты из корзины. True, если бот готов положить их снова."""
        if not self.cart.emptied or not self.added or time.time() < self._look_again_at or not self.logged_in():
            return False
        if self._reserve_over():
            self.cart.emptied = False
            return False
        listed = self._look_into_cart()
        self._look_again_at = time.time() + LOOK_AGAIN_S
        if listed is None:                   # вход истёк или сайт молчит: спросим позже
            return False
        self.cart.emptied = False
        if listed:
            self.cart.count = max(self.cart.count or 0, 1)
            return False
        self.lost += 1
        again = self.lost <= MAX_LOST and not self._over()
        text = CLEANED + ("Кладу их снова" if again else "Проверьте корзину и вход в Chrome")
        notify("kazcoins: корзина опустела", text)
        if not again:
            self.state.update(problem=text)
            return False
        for c in self.added:
            self.closed.discard(c["id"])
            self.spent -= c["qty"] * (plan.number(c.get("price")) or 0)
        self._new_cart()
        self.cart.reserved_until = None
        self.state.update(added=[], unsure=False, failed=[], cart_until=None, search_until=None)
        return True

    def _look_into_cart(self) -> int | None:
        """Сколько филиалов в корзине на самом деле. None, если узнать не вышло. После этой страницы
        и сам сайт перестаёт считать, что убранные монеты лежат в корзине."""
        parked = self._parked is not None
        page, self.cart.listed = self._work_page(), None
        try:
            page.goto(api.SITE + CART_PATH, wait_until="domcontentloaded", timeout=20000)
            end = time.time() + 8
            while self.cart.listed is None and time.time() < end and not is_login_url(page.url):
                self.hold(100)
                self.cart.refresh()
            page.goto(f"{api.SITE}/en/catalog", wait_until="domcontentloaded", timeout=20000)
        except BrowserGone:
            raise
        except Exception as e:
            log("корзину проверить не удалось:", type(e).__name__)
        if parked:
            self._parked = page.url
        return self.cart.listed

    def _try(self, step: plan.Step, o) -> bool:
        """False, если сейчас нельзя купить вообще ничего."""
        coin = step.coin
        cid = coin["id"]
        price = plan.number(coin.get("price"))
        cap = None
        if o.budget:
            cap = (o.budget - self.spent) // price if price else 0
            if cap <= 0:
                return True                  # предыдущие монеты забрали больше, чем рассчитывали
        ask = o.pick.get(cid)                # сколько штук просили, 0 = до лимита
        if ask:
            cap = ask if cap is None else min(ask, cap)
        name = coin.get("name") or f"#{cid}"
        self.state.update(stage="adding")
        single = o.branch_mode in ("one", "best")
        places = () if self.blind else step.places
        pinned = self.branch if single and not places else None
        r = add_to_cart(self._work_page(), coin, o.qty == "max" or ask is not None, o.branch or pinned, self.pump, self.hold,
                        self.cart, on_captcha=self._captcha, places=places,
                        several=o.branch_mode == "many", cap=cap,
                        captcha_s=CAPTCHA_WITH_CART_S if self.has_cart else None)

        if r.status == "wait":
            log(f"{name}: {r.reason}")
            self.page_problem = "" if r.reason == SHOP_CLOSED else r.reason
            self.state.update(stage="searching", problem=self.page_problem)
            return False
        self.page_problem = r.reason if r.reason == NO_CHECK else ""
        if r.status == "added":
            self.closed.add(cid)
            self.failed.pop(cid, None)
            self.spent += r.qty * (price or 0)
            self.added.append({**coin_card(coin), "qty": r.qty, "branch": r.branch,
                               "branches": r.branches})
            self.used += [b for b in r.branches if b not in self.used]
            if not o.branch and not self.branch and o.branch_mode != "any":
                self.branch = r.branches[0]
                if single:
                    self.blind = not (places and plan.find_branch(places[0], r.branches))
                    log(f"дальше все монеты беру в филиале «{self.branch}»")
            log(f"В КОРЗИНЕ: {name} ×{r.qty}, филиал «{r.branch}»")
            self._cart_started(o)
            if len(self.added) <= 5:
                notify("kazcoins: монета в корзине",
                       f"{name} ×{r.qty}, {r.branch}. На оплату около 15 минут")
        elif r.status == "unsure":
            self.closed.add(cid)
            self.spent += r.qty * (price or 0)
            self.unsure = True
            self._fail(coin, r.reason)
            self._cart_started(o)
            notify("kazcoins: проверьте корзину", f"{name}: сайт не ответил, попала ли монета в корзину")
        elif r.status == "login":
            self._login_rejected()
            log(f"{name}: {r.reason}")
        else:
            self.tries[cid] = self.tries.get(cid, 0) + 1
            self._asked.pop(cid, None)                   # остатки могли измениться, спросим снова
            self.stock.pop(cid, None)
            log(f"{name}: {r.reason} (попытка {self.tries[cid]} из {MAX_TRIES})")
            if r.status == "never" or self.tries[cid] >= MAX_TRIES:
                self.closed.add(cid)
                if r.status == "retry":
                    self.again_at[cid] = time.time() + TRY_AGAIN_S
                self._fail(coin, r.reason)
                if "кнопк" in r.reason:
                    notify("kazcoins", f"Не нашёл кнопку «В корзину» у монеты #{cid}. "
                                       "Добавьте её вручную, я ищу дальше")
        self.state.update(added=self.added, failed=list(self.failed.values()),
                          branch=self.branch or o.branch, unsure=self.unsure,
                          limits={str(i): n for i, n in self.cart.limits.items()})
        return True

    def _fail(self, coin: dict, reason: str):
        self.failed[coin["id"]] = {**coin_card(coin), "reason": reason}

    def _cart_started(self, o):
        """Корзина больше не пустая: запоминаем вкладки, таймер и время на остальные монеты."""
        for p in self._pages():
            if is_checkout_url(p.url):
                self.cart_tabs[p] = p.url
        if self.state.get("cart_until") is None:
            self.state.update(cart_until=(now_almaty() + RESERVE).isoformat())
        if self.search_until is None:
            self.search_until = now_almaty() + timedelta(minutes=o.after_first_minutes or COLLECT_MIN)
            if o.after_first_minutes:
                self.state.update(search_until=self.search_until.isoformat())

    def _checkout(self, open_cart: bool, go_on: bool = False) -> bool:
        """Дальше платит человек. Бот ждёт, пока он закроет Chrome. Если go_on, то после
        оплаты (или когда выйдет время корзины) возвращает True: можно искать дальше."""
        go_on = go_on and not self._over()
        if not self.page.is_closed():
            self._parked = self.page.url
        if open_cart and self.has_cart:
            self._show_cart()
        n = len(self.added)
        pieces = sum(c["qty"] for c in self.added)
        if not go_on:
            self.awake.off()
        more = bool(self.done) and not open_cart
        self.state.update(stage="checkout", problem="", can_go_on=go_on, message=(
            "Поиск закончен" if not self.has_cart else "Проверьте корзину в Chrome" if not n else
            "Закончите прошлую оплату и нажмите «Показать корзину»" if more else "Оплатите заказ в окне Chrome"))
        log(f"в корзине разных монет: {n}, штук: {pieces}. "
            + ("После оплаты продолжу поиск" if go_on else "Поиск закончен, Chrome больше не трогаю"))
        if self.has_cart and (open_cart or more):
            notify("kazcoins: пора платить", f"В корзине {pieces} шт. На оплату около 15 минут")
        seen = bool(self.cart.count)         # сайт уже говорил, что корзина не пустая
        login = True
        try:
            while True:
                self.hold(300)
                self.cart.refresh()
                if self._cart_cleaned():
                    self.awake.on()
                    return True
                if self.has_cart and (now := self.logged_in()) != login:
                    login = now
                    self.state.update(problem="" if now else "Вход истёк. " + LOGIN_TEXT + ", корзину открою сам")
                    if now:
                        log("вход выполнен, открываю корзину")
                        self._show_cart()
                    else:
                        notify("kazcoins: войдите заново", "Вход истёк. " + LOGIN_TEXT)
                if self.cart.reserved_until:
                    self.state.update(cart_until=self.cart.reserved_until.isoformat())
                seen = seen or bool(self.cart.count)
                if go_on and self.by_shop and time.time() - self.hours_at > HOURS_S:
                    self._look_hours()
                if go_on and self._over():
                    go_on = False
                    self.state.update(can_go_on=False)
                try:
                    cmd, _ = self.commands.get_nowait()
                except queue.Empty:
                    cmd = None
                if cmd == "checkout":
                    self._show_cart()
                elif go_on and (cmd == "go_on" or (seen and self.cart.count == 0) or self._reserve_over()):
                    return True
        except BrowserGone:
            self.state.update(stage="finished", message="Окно Chrome закрыто, работа закончена")
            raise

    def _reserve_over(self) -> bool:
        until = self.state.get("cart_until")
        return bool(until) and now_almaty() > datetime.fromisoformat(until) + timedelta(minutes=1)

    def _show_cart(self):
        tab = next((p for p in self._pages() if is_checkout_url(p.url)), None)
        try:
            if tab is None:
                tab = self.ctx.new_page()
                resp = tab.goto(api.SITE + CART_PATH, wait_until="domcontentloaded", timeout=20000)
                if resp is not None and resp.status >= 400:
                    log("не нашёл страницу корзины, откройте корзину на сайте сами")
            self._show(tab)
        except Exception as e:
            log("корзина не открылась, откройте её на сайте сами:", type(e).__name__)
