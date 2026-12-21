"""Страница монеты: выбрать филиал, положить в корзину, понять, получилось ли."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from . import api
from .osutil import log, notify
from .schedule import ALMATY

BUTTON_WAIT_S = 8
MODAL_WAIT_S = 5
CONFIRM_WAIT_S = 40
CAPTCHA_WAIT_S = 120

RESERVE = timedelta(minutes=15)

OPEN_PATTERNS = ["To Basket", "В корзину", "Buy now", "Купить сейчас", "Сатып алу",
                 "Себетке", "Корзинаға"]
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
    """
    status: str
    qty: int = 0
    branch: str | None = None
    reason: str = ""


class CartWatch:
    """Читает ответы о корзине, которые сайт и так получает. Своих запросов не делает."""

    ADD = re.compile(r"/api/cart/add/(\d+)")

    def __init__(self, ctx):
        self._finished: list = []
        self.count: int | None = None
        self.reserved_until: datetime | None = None
        self.authorized: bool | None = None   # None: сайт ещё не проверял вход
        # {coin, status, message}; message = None, пока тело ответа не пришло
        self.adds: list[dict] = []
        self._by_request: dict = {}
        ctx.on("response", self._on_response)
        ctx.on("requestfinished", self._on_finished)

    @staticmethod
    def _about_cart(req) -> bool:
        # calculate отвечает и без входа, о корзине ничего не говорит
        return "/api/cart/" in req.url and "/calculate/" not in req.url and req.method != "OPTIONS"

    def _on_response(self, resp):
        """Код ответа известен сразу. Тело здесь читать нельзя: если страница
        ушла на другой адрес, оно не придёт никогда и чтение зависнет."""
        req = resp.request
        if not self._about_cart(req):
            return
        m = self.ADD.search(resp.url)
        if m:
            entry = {"coin": int(m.group(1)), "status": resp.status, "message": None}
            self.adds.append(entry)
            self._by_request[req] = entry
        if resp.status == 401:
            self.authorized = False
        elif resp.status < 400:
            self.authorized = True

    def _on_finished(self, req):
        if self._about_cart(req):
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
            if status != 200 or not isinstance(body, dict):
                continue
            path, data = req.url.split("?")[0].rstrip("/"), body.get("data")
            if path.endswith("/api/cart/v2/count"):
                n = data.get("count") if isinstance(data, dict) else data
                if isinstance(n, int):
                    self.count = n
            elif path.endswith("/api/cart/v2") and isinstance(data, list):
                self._read_reserve(data)

    def _read_reserve(self, items: list):
        times = []
        for it in items:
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


def has_any_text(page, patterns: list[str]) -> bool:
    try:
        return any(page.get_by_text(p).count() > 0 for p in patterns)
    except Exception:
        return False


def read_limit(page) -> int | None:
    """Ищет на странице 'Limit N pcs.' / 'Лимит N шт'."""
    try:
        body = page.inner_text("body", timeout=3000)
    except Exception:
        return None
    for pat in (r"Limit\s+(\d+)\s*pcs", r"Лимит\s*(\d+)\s*шт", r"Шектеу\s*(\d+)"):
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
    """Строки филиалов: [{name, text, plus}]. plus = None, если выбрать нельзя."""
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
                    rows.append({"text": txt, "name": re.split(r"[\n\t]", txt)[0].strip(),
                                 "plus": plus.first if ok else None})
            except Exception:
                continue
            if any(r["plus"] for r in rows) or (rows and sel == "tbody tr"):
                return rows
    return []


def captcha_visible(page) -> bool:
    """Только видимая reCAPTCHA v2. Обычный значок v3 не считается."""
    for sel in ("#recaptcha-anchor", "iframe[src*='recaptcha/api2/bframe']", "div.rc-imageselect"):
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                return True
        except Exception:
            pass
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

def add_to_cart(page, coin: dict, want_max: bool, branch: str | None,
                pump: Callable[[int], None], hold: Callable[[int], None],
                cart: CartWatch, on_captcha: Callable[[bool], None] = lambda on: None) -> AddResult:
    """
    pump(ms) ждёт и может прерваться по команде «Остановить».
    hold(ms) ждёт без прерывания: после отправки надо узнать, чем кончилось.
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
        return AddResult("retry", reason=f"страница не открылась ({type(e).__name__})")

    end = time.time() + BUTTON_WAIT_S
    while not has_any_text(page, OPEN_PATTERNS):
        if "shop_disabled" in page.url:
            return AddResult("retry", reason="банк временно отключил магазин")
        if is_login_url(page.url):
            return AddResult("login", reason="сайт просит войти")
        if time.time() > end:
            return AddResult("retry", reason="не нашёл кнопку «В корзину»")
        pump(100)

    limit = read_limit(page)
    if limit is None and want_max:
        limit = api.order_limit(cid)
    if limit is not None and limit <= 0:
        return AddResult("never", reason="лимит на человека исчерпан")
    want = 1
    if want_max:
        if limit is None:
            log(f"лимит для #{cid} узнать не удалось, беру 1 шт.")
        else:
            want = max(1, min(limit, coin.get("quantity") or 1))
            log(f"лимит на человека {limit}, беру до {want}")

    if not click_by_text(page, OPEN_PATTERNS):
        return AddResult("retry", reason="не нажалась кнопка «В корзину»")

    end = time.time() + MODAL_WAIT_S
    while not modal_open(page) and time.time() < end:
        if is_login_url(page.url):
            return AddResult("login", reason="сайт просит войти")
        pump(100)

    # Строки филиалов могут появиться чуть позже самого окна.
    end = time.time() + MODAL_WAIT_S
    rows = branch_rows(page)
    while not any(r["plus"] for r in rows) and time.time() < end:
        pump(150)
        rows = branch_rows(page)

    if branch:
        row = next((r for r in rows if branch.lower() in r["text"].lower() and r["plus"]), None)
        if row is None:
            escape()
            return AddResult("retry", branch=branch, reason=f"нет в филиале «{branch}»")
    else:
        row = next((r for r in rows if r["plus"]), None)
        if row is None:
            escape()
            return AddResult("retry", reason="ни в одном филиале нет монеты")

    got = 0
    for _ in range(want):
        try:
            if not row["plus"].is_enabled():
                break
            row["plus"].click(timeout=2000)
        except Exception:
            break
        got += 1
        pump(150)
    if got == 0:
        escape()
        return AddResult("retry", branch=row["name"], reason="не удалось выбрать количество")
    log(f"филиал «{row['name']}», штук: {got}")

    cart.refresh()
    count_before = cart.count
    adds_before = len(cart.adds)
    if not click_submit(page):
        escape()
        return AddResult("retry", branch=row["name"], reason="не нашёл кнопку подтверждения")

    # Дальше монета может оказаться в корзине, поэтому ждём без прерывания.
    submitted = time.time()
    end = submitted + CONFIRM_WAIT_S
    captcha = refused = False
    result = None
    while result is None and time.time() < end:
        hold(150)
        cart.refresh()
        answer = next((a for a in cart.adds[adds_before:] if a["coin"] == cid), None)
        if answer:
            status, msg = answer["status"], answer["message"]
            if status < 300:
                result = AddResult("added", got, row["name"])
            elif status == 401:
                result = AddResult("login", reason="сайт просит войти")
            elif status == 403:
                refused = True               # сайт покажет капчу и повторит запрос сам
                adds_before = len(cart.adds)
            elif msg is not None or time.time() - submitted > 3:
                msg = msg or f"ошибка {status}"
                if "limit" in msg.lower() or "лимит" in msg.lower():
                    result = AddResult("never", branch=row["name"],
                                       reason="лимит на человека исчерпан")
                else:
                    result = AddResult("retry", branch=row["name"], reason=f"сайт отказал: {msg}")
        if result:
            break
        if is_login_url(page.url):
            result = AddResult("login", reason="сайт просит войти")
        elif (is_checkout_url(page.url)
              or (count_before is not None and (cart.count or 0) > count_before)
              or page.locator("text=/successfully added|успешно добавлен/i").count() > 0):
            result = AddResult("added", got, row["name"])
        elif not captcha and captcha_visible(page):
            captcha = True
            end = time.time() + CAPTCHA_WAIT_S
            on_captcha(True)
            notify("kazcoins", "Поставьте галочку «Я не робот» в окне Chrome")
    if captcha:
        on_captcha(False)
    if result is None:
        result = (AddResult("retry", branch=row["name"], reason="капча не пройдена")
                  if captcha or refused else
                  AddResult("unsure", got, row["name"], "сайт не ответил, проверьте корзину"))
    if result.status in ("retry", "never"):
        escape()
    return result
