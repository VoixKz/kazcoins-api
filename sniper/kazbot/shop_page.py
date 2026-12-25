"""Страница монеты: выбрать филиал, положить в корзину, понять, получилось ли."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from . import api
from .osutil import log
from .plan import city, find_branch
from .schedule import ALMATY

BUTTON_WAIT_S = 8
MODAL_WAIT_S = 8
CONFIRM_WAIT_S = 40
CAPTCHA_WAIT_S = 300        # столько ждём человека, пока на экране капча
CAPTCHA_LOAD_S = 20         # столько капча может появляться после отказа сайта
CHECK_READY_S = 15          # столько ждём, пока на странице загрузится проверка Google
SEND_WAIT_S = 20            # за это время страница должна хотя бы отправить запрос
RENEW_WAIT_S = 10           # за это время сайт сам продлевает вход после отказа 401
PLUS_WAIT_S = 4

RESERVE = timedelta(minutes=15)
SHOP_CLOSED = "Магазин сейчас закрыт"
NO_CHECK = "сайт не отправил запрос: не загрузилась проверка Google. Проверьте VPN и антивирус"
PAGE_FAILED = "Chrome не открывает сайт магазина, хотя интернет есть. Проверьте VPN и прокси"

# Кнопка своей монеты: у похожих монет внизу страницы надписи нет. В узком окне сайт прячет
# и эту надпись, но в коде страницы она остаётся. «Купить сейчас» ведёт в другое окно.
OPEN_BUTTON = re.compile(r"(?<!added )to basket|в корзину|себетке", re.I)
IN_CART_BUTTON = re.compile(r"added to basket|в корзине|себетте", re.I)
SUBMIT_PATTERNS = ["Add to cart", "Add To Basket", "Добавить в корзину", "Добавить",
                   "Қосу", "Подтвердить"]


@dataclass
class AddResult:
    """
    status:
      added  - монета точно в корзине
      retry  - не вышло, можно попробовать ещё
      never  - повторять бесполезно
      unsure - запрос ушёл, но ответа нет: повтор мог бы добавить монету дважды
      login  - сайт требует войти
      wait   - сейчас купить нельзя ничего (магазин закрыт, страница не открылась)
    """
    status: str
    qty: int = 0
    branch: str | None = None               # текстом, для человека
    reason: str = ""
    branches: list[str] = field(default_factory=list)    # откуда взяли, главный первым


class CartWatch:
    """Читает ответы о корзине, которые сайт и так получает. Своих запросов не делает."""

    ADD = re.compile(r"/api/cart/add/(\d+)")
    RENEW = "/api/v2/refresh-token"         # этим запросом сайт сам продлевает вход
    ORDER = re.compile(r"/api/order(\?|$)")

    def __init__(self, ctx):
        self._finished: list = []
        self.count: int | None = None
        self.reserved_until: datetime | None = None
        self.authorized: bool | None = None   # None: сайт ещё не проверял вход
        self.limits: dict[int, int] = {}      # лимит на человека, как его сказал сайт
        self.stock: dict[int, dict[str, int]] = {}    # остатки в окне выбора филиала
        # {coin, status, message, count}; message = None, пока тело ответа не пришло
        self.adds: list[dict] = []
        self.sent = 0                         # сколько раз страница отправляла монету в корзину
        self.emptied = False                  # сайт убрал монеты: заказа не было, человек их не удалял
        self.listed: int | None = None        # сколько филиалов в последнем списке корзины
        self._asked: dict = {}                # вопросы о корзине: когда отправлены
        self._changed_at = 0.0                # когда корзина менялась: ответы на вопросы до этого устарели
        self._by_request: dict = {}
        self._adding: set = set()             # запросы без ответа
        self._renewing: set = set()
        self._denied_at: float | None = None  # сайт отказал во входе, но может его продлить
        ctx.on("request", self._on_request)
        ctx.on("response", self._on_response)
        ctx.on("requestfinished", self._on_finished)
        ctx.on("requestfailed", self._on_failed)

    @property
    def sending(self) -> bool:
        """Монета прямо сейчас отправляется в корзину."""
        return bool(self._adding)

    @property
    def renewing(self) -> bool:
        """Сайт прямо сейчас продлевает вход. Уйти со страницы в этот момент значит его потерять."""
        return bool(self._renewing)

    def _on_request(self, req):
        if req.method == "OPTIONS":
            return
        if self.ADD.search(req.url):
            self.sent += 1
            self._adding.add(req)
        elif self.RENEW in req.url:
            self._renewing.add(req)
        elif self._about_cart(req):
            self._asked[req] = time.time()

    def _on_failed(self, req):
        self._asked.pop(req, None)
        self._done(req)

    def _done(self, req):
        self._adding.discard(req)
        self._renewing.discard(req)

    def denied(self) -> bool:
        """Сайт отказал во входе и так его и не продлил."""
        return self._denied_at is not None and not self._renewing and time.time() - self._denied_at > RENEW_WAIT_S

    def forget_login(self):
        """Отказ учтён. Следующий вход судим заново, а не по старому отказу."""
        self.authorized = self._denied_at = None

    @staticmethod
    def _about_cart(req) -> bool:
        return "/api/cart/" in req.url and req.method != "OPTIONS"

    def _on_response(self, resp):
        """Код ответа известен сразу. Тело здесь читать нельзя: если страница
        ушла на другой адрес, оно не придёт никогда и чтение зависнет."""
        req = resp.request
        if self.RENEW in req.url and req.method != "OPTIONS":
            self._renewing.discard(req)
            self._denied_at = None
            if resp.status >= 400:
                self.authorized = False
            return
        if resp.status < 300 and (self.ORDER.search(req.url) and req.method == "POST"
                                  or "/api/cart/v2/remove/" in req.url and req.method == "DELETE"):
            self.count, self.emptied, self._changed_at = None, False, time.time()   # заказ или убрал человек
        if not self._about_cart(req):
            return
        m = self.ADD.search(resp.url)
        if m:
            self._adding.discard(req)
            entry = {"coin": int(m.group(1)), "status": resp.status, "message": None,
                     "count": self._sent_count(req), "by_hand": self._after_captcha(req)}
            self.adds.append(entry)
            self._by_request[req] = entry
            if resp.status < 300:
                self.count, self.emptied, self._changed_at = max(self.count or 0, 1), False, time.time()
        if resp.status == 401:
            if self._denied_at is None:
                self._denied_at = time.time()
        elif resp.status < 400:
            self.authorized, self._denied_at = True, None

    @staticmethod
    def _after_captcha(req) -> bool:
        """Запрос отправлен после галочки «Я не робот», а не с первого раза."""
        try:
            return json.loads(req.post_data)["recaptcha_version"] == 2
        except Exception:
            return False

    def _counted(self, n: int):
        if n == 0 and self.count:
            self.emptied = True
        self.count = n

    @staticmethod
    def _sent_count(req) -> int | None:
        """Сколько штук страница на самом деле отправила в корзину."""
        try:
            n = sum(int(b["count"]) for b in json.loads(req.post_data)["branches"])
            return n if n > 0 else None
        except Exception:
            return None

    LIMIT = re.compile(r"/api/cart/v2/calculate/order/limit/(\d+)")
    STOCK = re.compile(r"/api/coin/(\d+)/quantity")

    def _on_finished(self, req):
        self._done(req)
        if self._about_cart(req) or self.STOCK.search(req.url):
            self._finished.append(req)

    def refresh(self):
        batch, self._finished = self._finished, []
        for req in batch:
            entry = self._by_request.pop(req, None)
            try:
                resp = req.response()
                status, body = resp.status, resp.json()
            except Exception:
                status, body = 0, None
            if entry is not None:
                entry["message"] = str(body.get("message") or "") if isinstance(body, dict) else ""
            if self._asked.pop(req, self._changed_at) < self._changed_at:
                continue
            if status == 200 and self._about_coin(req.url, body):
                continue
            if status != 200 or not isinstance(body, dict):
                continue
            path, data = req.url.split("?")[0].rstrip("/"), body.get("data")
            if path.endswith("/api/cart/v2/count"):
                n = data.get("total_count", data.get("count")) if isinstance(data, dict) else data
                if isinstance(n, int):
                    self._counted(n)
            elif path.endswith("/api/cart/v2") and isinstance(data, list):
                self._read_reserve(data)
                self.listed = len(data)
                if not data:
                    self._counted(0)

    def _about_coin(self, url: str, body) -> bool:
        limit, stock = self.LIMIT.search(url), self.STOCK.search(url)
        if limit:
            data = body.get("data") if isinstance(body, dict) else None
            n = data.get("limit") if isinstance(data, dict) else None
            self.limits[int(limit.group(1))] = int(n) if str(n).isdigit() else 0
        elif stock:
            found = api.read_branches(body)
            if found is not None:
                self.stock[int(stock.group(1))] = found
        return bool(limit or stock)

    def _read_reserve(self, items: list):
        """Монеты лежат внутри филиалов: [{branch, carts: [{reserved_at, ...}]}]."""
        times = []
        for it in [c for b in items if isinstance(b, dict) for c in b.get("carts") or [b]]:
            raw = it.get("reserved_at") if isinstance(it, dict) else None
            if not raw:
                continue
            try:
                t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            times.append(t if t.tzinfo else t.replace(tzinfo=ALMATY))
        self.reserved_until = min(times) + RESERVE if times else None


# ------------------------------------------------------------ мелочи страницы

def is_login_url(url: str) -> bool:
    return bool(re.search(r"/(login|sign-?in|auth)(/|\?|#|$)", url))


def is_checkout_url(url: str) -> bool:
    return bool(re.search(r"/(checkout|cart|basket|payment)(/|\?|#|$)", url))


def click_by_text(page, patterns: list[str]) -> bool:
    for pat in patterns:
        for loc in (page.get_by_role("button", name=pat), page.get_by_text(pat)):
            try:
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    return True
            except Exception:
                pass
    return False


def coin_button(page, pattern: re.Pattern):
    """Кнопка с такой надписью или None."""
    try:
        loc = page.locator("button").filter(has_text=pattern)
        return loc.first if loc.count() > 0 else None
    except Exception:
        return None


def read_limit(page) -> int | None:
    """'Limit N pcs.' в окне выбора филиала. До его открытия сайт лимит не показывает."""
    try:
        body = page.inner_text("body", timeout=3000)
    except Exception:
        return None
    for pat in (r"Limit\s+(\d+)\s*pcs", r"Лимит\s*(\d+)\s*шт", r"Лимит\s*(\d+)\s*дана"):
        m = re.search(pat, body, re.I)
        if m:
            return int(m.group(1))
    return None


def modal_open(page) -> bool:
    for sel in (".ant-modal", "[role=dialog]", ".ant-drawer-content"):
        try:
            if page.locator(f"{sel}:visible").count() > 0:
                return True
        except Exception:
            continue
    return False


def branch_rows(page) -> list[dict]:
    """Строки филиалов: [{name, text, row, plus}]. plus = None, если выбрать нельзя."""
    scopes = [page.locator(".ant-modal:visible").last] if modal_open(page) else []
    scopes.append(page)
    for scope in scopes:
        for sel in ("tbody tr", ".branch-row", "[class*='branch'] > div", "ul li"):
            rows = []
            try:
                trs = scope.locator(sel)
                for i in range(trs.count()):
                    tr = trs.nth(i)
                    txt = tr.inner_text(timeout=800).strip()
                    if not txt or len(txt) > 200:
                        continue
                    plus = tr.locator("button").filter(has_text="+")
                    ok = plus.count() > 0 and plus.first.is_enabled()
                    rows.append({"text": txt, "name": re.split(r"[\n\t]", txt)[0].strip(), "row": tr,
                                 "plus": plus.first if ok else None})
            except Exception:
                continue
            if any(r["plus"] for r in rows) or (rows and sel == "tbody tr"):
                return rows
    return []


def picked_in(row: dict) -> int:
    """Сколько штук выбрано в строке: число между «-» и «+». Пока ничего, там один «+»."""
    m = re.search(r"[-−–]\s*(\d+)\s*\+", row["row"].inner_text(timeout=1000))
    return int(m.group(1)) if m else 0


def press_plus(row: dict, pump: Callable[[int], None]) -> bool:
    """Одно нажатие «+». Со второй штуки сайт сам проверяет остаток и может отказать,
    поэтому считаем не нажатия, а число на странице."""
    try:
        if not row["plus"].is_enabled():
            return False
        before = picked_in(row)
        row["plus"].click(timeout=4000)
    except Exception:
        return False
    # Первую штуку сайт даёт всегда, молчит только медленная страница. Дальше молчание значит лимит.
    patience = 8 if before else 40
    end, still = time.time() + PLUS_WAIT_S, 0
    while time.time() < end and still < patience:
        pump(60)
        try:
            if picked_in(row) > before:
                return True
            busy = "loading" in (row["plus"].get_attribute("class", timeout=1000) or "")
        except Exception:
            return False
        still = 0 if busy else still + 1
    return False


def captcha_visible(page):
    """Галочка «Я не робот» или задание с картинками, если они на экране, иначе None.
    Значок reCAPTCHA в углу страницы есть всегда, это не капча: у него size=invisible."""
    try:
        for frame in page.locator("iframe[src*='recaptcha/']").all():
            src = frame.get_attribute("src", timeout=500) or ""
            if ("/anchor" in src and "size=invisible" not in src or "/bframe" in src) and frame.is_visible():
                return frame
    except Exception:
        pass
    return None


def wait_check_ready(page, pump: Callable[[int], None]) -> bool:
    """Ждёт, пока на странице загрузится проверка Google. Без неё кнопка сайта молча ломается."""
    end = time.time() + CHECK_READY_S
    while time.time() < end:
        try:
            if page.evaluate("() => !document.querySelector(\"script[src*='recaptcha/api.js']\")"
                             " || typeof (window.grecaptcha || {}).execute === 'function'"):
                return True
        except Exception:
            return True
        pump(100)
    return False


def click_submit(page) -> bool:
    for sel in (".ant-modal-footer button.ant-btn-primary", ".ant-modal .ant-btn-primary",
                ".ant-modal-footer button"):
        try:
            loc = page.locator(f"{sel}:visible")
            for i in range(loc.count()):
                txt = loc.nth(i).inner_text(timeout=800).strip().lower()
                if any(k in txt for k in ("add", "добав", "қос", "подтверд", "ok")):
                    loc.nth(i).click(timeout=5000)
                    return True
            if sel.endswith("button.ant-btn-primary") and loc.count() == 1:
                loc.first.click(timeout=5000)
                return True
        except Exception:
            continue
    return click_by_text(page, SUBMIT_PATTERNS)


# ------------------------------------------------------------ добавление

def choose_rows(rows: list[dict], branch: str | None, places, several: bool,
                stock: dict[str, int] | None = None) -> list[dict]:
    """Из каких строк брать, по очереди. stock: остатки, которые сайт сказал странице:
    сам он показывает «+» и там, где монеты нет."""
    free = [r for r in rows if r["plus"] and (stock or {}).get(r["name"]) != 0]
    if branch:
        return [r for r in free if branch.lower() in r["text"].lower()][:1]
    names = [r["name"] for r in rows]
    out, known = [], False
    for name in places:
        same = find_branch(name, names)
        known = known or same is not None
        out += [r for r in free if r["name"] == same][:1]
    if several:
        return out + [r for r in free if r not in out]
    if known:
        return out[:1]
    if places and free:
        log("на странице филиалы называются иначе, беру первый доступный")
    return free[:1]


def add_to_cart(page, coin: dict, want_max: bool, branch: str | None,
                pump: Callable[[int], None], hold: Callable[[int], None],
                cart: CartWatch, on_captcha: Callable[[bool], None] = lambda on: None,
                places=(), several: bool = False, cap: int | None = None,
                captcha_s: float | None = None) -> AddResult:
    """
    pump(ms) ждёт и может прерваться по команде «Остановить».
    hold(ms) ждёт без прерывания: после отправки надо узнать, чем кончилось.
    branch: только этот филиал. places: филиалы из расчёта, по очереди.
    several: недостающее добирать из других филиалов. cap: больше штук брать нельзя (сумма).
    on_captcha(True) зовёт человека поставить галочку, captcha_s: сколько его ждать.
    """
    cid = coin["id"]

    def escape():
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass

    log(f"открываю монету #{cid}")
    try:
        page.goto(f"{api.SITE}/en/catalog/{cid}", wait_until="domcontentloaded", timeout=20000)
    except Exception as e:
        log("страница не открылась:", type(e).__name__)
        return AddResult("wait", reason=PAGE_FAILED)

    end = time.time() + BUTTON_WAIT_S
    while (button := coin_button(page, OPEN_BUTTON)) is None:
        if "shop_disabled" in page.url:
            return AddResult("wait", reason="Банк временно отключил магазин")
        if is_login_url(page.url):
            return AddResult("login", reason="сайт просит войти")
        if coin_button(page, IN_CART_BUTTON) is not None:
            return AddResult("never", reason="уже лежит в корзине")
        if time.time() > end:
            # Пока магазин закрыт, кнопок покупки на странице нет совсем.
            return (AddResult("retry", reason="не нашёл кнопку «В корзину»")
                    if api.is_open(api.working_hours()) else
                    AddResult("wait", reason=SHOP_CLOSED))
        pump(100)

    cart.refresh()
    cart.limits.pop(cid, None)
    cart.stock.pop(cid, None)
    try:
        button.click(timeout=4000)
    except Exception:
        return AddResult("retry", reason="не нажалась кнопка «В корзину»")

    # Сначала сайт спрашивает лимит и остатки, потом открывает окно. Если нельзя, не открывает.
    end = time.time() + MODAL_WAIT_S
    while not modal_open(page):
        cart.refresh()
        if is_login_url(page.url):
            return AddResult("login", reason="сайт просит войти")
        if cart.limits.get(cid) == 0:
            return AddResult("never", reason="лимит на человека исчерпан")
        if is_checkout_url(page.url):
            return AddResult("never", reason="уже лежит в корзине")
        if time.time() > end:
            return AddResult("retry", reason="окно выбора филиала не открылось")
        pump(100)

    # Строки филиалов могут появиться чуть позже самого окна.
    end = time.time() + MODAL_WAIT_S
    rows = branch_rows(page)
    while not any(r["plus"] for r in rows) and time.time() < end:
        pump(150)
        rows = branch_rows(page)

    cart.refresh()
    limit = read_limit(page) or cart.limits.get(cid)
    want = 1
    if want_max:
        if limit is None:
            log(f"лимит для #{cid} узнать не удалось, беру 1 шт.")
        else:
            want = limit
            log(f"лимит на человека {limit}")
    if cap is not None:
        want = min(want, cap)

    chosen = choose_rows(rows, branch, places, several, cart.stock.get(cid))
    if not chosen:
        escape()
        only = branch or (places[0] if places and any(r["plus"] for r in rows) else None)
        return AddResult("retry", branch=only, reason=f"нет в филиале «{city(only)}»" if only else
                         "ни в одном филиале нет монеты")

    parts: list[tuple[str, int]] = []
    got = 0
    for row in chosen:
        n = 0
        while got < want and press_plus(row, pump):
            n += 1
            got += 1
        if n:
            parts.append((row["name"], n))
        if got >= want:
            break
    if got == 0:
        escape()
        return AddResult("retry", branch=chosen[0]["name"], reason="не удалось выбрать количество")
    where = parts[0][0] if len(parts) == 1 else ", ".join(f"{b} ({n})" for b, n in parts)
    log(f"филиал «{where}», штук: {got}")

    def added(n: int | None = None) -> AddResult:
        if n is not None and n != got:
            log(f"сайт отправил в корзину {n} шт., а не {got}")
        return AddResult("added", n or got, where, branches=[b for b, _ in parts])

    if not wait_check_ready(page, pump):
        return AddResult("retry", branch=where, reason=NO_CHECK)
    cart.refresh()
    adds_before, sent_before = len(cart.adds), cart.sent
    if not click_submit(page):
        escape()
        return AddResult("retry", branch=where, reason="не нашёл кнопку подтверждения")

    # Дальше монета может оказаться в корзине, поэтому ждём без прерывания.
    submitted = time.time()
    end = submitted + CONFIRM_WAIT_S
    asked = 0.0                              # когда сайт попросил капчу
    shown = denied = False
    result = None
    try:
        while result is None and time.time() < end:
            # Пока на экране капча, в корзину ничего не попадёт: здесь прерваться можно.
            (pump if asked and not cart.sending else hold)(150)
            cart.refresh()
            answer = next((a for a in cart.adds[adds_before:] if a["coin"] == cid), None)
            if answer:
                status, msg = answer["status"], answer["message"]
                if status < 300:
                    result = added(answer["count"])
                elif status == 401:          # сайт продлит вход и повторит запрос сам
                    denied = True
                    adds_before = len(cart.adds)
                elif status == 403 and answer["by_hand"]:
                    result = AddResult("retry", branch=where, reason="сайт не принял капчу, начинаю заново")
                elif status == 403:          # сайт покажет капчу и после неё повторит запрос сам
                    asked = asked or time.time()
                    adds_before = len(cart.adds)
                elif msg is not None or time.time() - submitted > 3:
                    msg = msg or f"ошибка {status}"
                    if "limit" in msg.lower() or "лимит" in msg.lower():
                        result = AddResult("never", branch=where, reason="лимит на человека исчерпан")
                    else:
                        result = AddResult("retry", branch=where, reason=f"сайт отказал: {msg}")
            if result:
                break
            if is_login_url(page.url) or denied and cart.denied():
                result = AddResult("login", reason="сайт просит войти")
            elif is_checkout_url(page.url) or page.locator("text=/successfully added|успешно добавлен/i").count() > 0:
                result = added()
            elif not shown and (box := captcha_visible(page)):
                shown, asked = True, asked or time.time()
                end = time.time() + (captcha_s or CAPTCHA_WAIT_S)
                try:
                    box.scroll_into_view_if_needed(timeout=1000)
                except Exception:
                    pass
                log("сайт просит поставить галочку «Я не робот», жду человека")
                on_captcha(True)
            elif asked and not shown and time.time() - asked > CAPTCHA_LOAD_S:
                result = AddResult("retry", branch=where, reason=NO_CHECK)
            elif shown and cart.sending:
                end = max(end, time.time() + CONFIRM_WAIT_S)
            elif shown and not modal_open(page):
                hold(1000)                   # окно закрывается и само, когда монета уже в корзине
                cart.refresh()
                if not cart.adds[adds_before:] and not cart.sending:
                    result = AddResult("retry", branch=where, reason="окно с капчей закрыли")
            elif not asked and not denied and cart.sent == sent_before and time.time() - submitted > SEND_WAIT_S:
                result = AddResult("retry", branch=where, reason=NO_CHECK)
    finally:
        if shown:
            on_captcha(False)
    if result is None:
        result = (AddResult("retry", branch=where, reason="капча не пройдена") if asked else
                  AddResult("login", reason="сайт просит войти") if denied else
                  AddResult("retry", branch=where, reason=NO_CHECK) if cart.sent == sent_before else
                  AddResult("unsure", got, where, "сайт не ответил, проверьте корзину"))
    if result.status in ("retry", "never"):
        escape()
    return result
