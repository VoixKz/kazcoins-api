"""
kazcoins sniper — отслеживает появление редких монет и кладёт их в корзину.

Схема работы:
  1. Открывает Chrome с профилем, где вы уже залогинены через ЭЦП.
  2. Ждёт 10:00 по времени Астаны (Asia/Almaty), за 3 мин до старта — прогрев.
  3. Опрашивает публичный /api/catalogue + /api/release-plans/soon-on-sale.
  4. Находит редкие монеты в наличии, кладёт в очередь.
  5. По одной добавляет в корзину (по 1 шт или по максимуму --qty).
  6. Оставляет браузер на /checkout. Оплачиваете сами (резерв ~15 мин).

Редкая монета = любое из:
  * prod_date == сегодня (день выпуска)
  * id в /api/release-plans/soon-on-sale (анонс)
  * выпущена за последние --max-age-days дней (по умолчанию 4000 = все)
  * is_sale_mobile_app_only == 1
Плюс обязательно quantity > 0 (есть остаток).

Капчу v3 проходит сам браузер. Если появится v2 — скрипт попросит нажать.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request
import ssl
from datetime import datetime, timedelta, timezone

API = "https://api-kazcoins.nationalbank.kz"
SITE = "https://kazcoins.nationalbank.kz"

# Asia/Almaty = UTC+5 (без перехода на летнее время с 2004 г.)
ALMATY = timezone(timedelta(hours=5))


# ================================================================ logging

def log(*a):
    ts = datetime.now(ALMATY).strftime("%H:%M:%S.%f")[:-3]
    print(f"[{ts}]", *a, flush=True)


def notify(title: str, message: str):
    """Уведомление ОС (macOS / Windows) + звук. Никогда не бросает исключений."""
    log("УВЕДОМЛЕНИЕ:", title, "-", message)

    if sys.platform == "darwin":
        try:
            safe_title = title.replace('"', "'")
            safe_msg = message.replace('"', "'")
            subprocess.run(
                ["osascript", "-e",
                 f'display notification "{safe_msg}" with title "{safe_title}" '
                 f'sound name "Glass"'],
                check=False, capture_output=True, timeout=8,
            )
        except Exception:
            pass

    elif sys.platform.startswith("win"):
        try:
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                "ContentType = WindowsRuntime] | Out-Null;"
                "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
                "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$x=$t.GetElementsByTagName('text');"
                f"$x.Item(0).AppendChild($t.CreateTextNode({json.dumps(title)})) | Out-Null;"
                f"$x.Item(1).AppendChild($t.CreateTextNode({json.dumps(message)})) | Out-Null;"
                "$n=[Windows.UI.Notifications.ToastNotification]::new($t);"
                "[Windows.UI.Notifications.ToastNotificationManager]"
                "::CreateToastNotifier('kazcoins').Show($n)"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           check=False, capture_output=True, timeout=10)
        except Exception:
            pass

    for _ in range(3):
        print("\a", end="", flush=True)
        time.sleep(0.2)


# ================================================================ HTTP / API

# На Windows/дефолтном Python сертификаты обычно в порядке; на macOS python.org
# сборка не видит системные сертификаты. Пробуем certifi, иначе системный контекст.
try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:
    _SSL_CTX = ssl.create_default_context()


def api_get(path: str, timeout: float = 10.0):
    req = urllib.request.Request(
        API + path,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as r:
        return json.loads(r.read().decode("utf-8"))


def try_api_get(path: str):
    try:
        return api_get(path)
    except Exception:
        return None


def working_hours():
    j = try_api_get("/api/working-hours")
    return (j or {}).get("data")


def catalogue():
    j = api_get("/api/catalogue?page=1&size=100&is_sale=1")
    return j.get("content", [])


def soon_on_sale_ids() -> set[int]:
    j = try_api_get("/api/release-plans/soon-on-sale")
    if not j:
        return set()
    items = j if isinstance(j, list) else j.get("data") or j.get("content") or []
    out: set[int] = set()
    for it in items:
        if isinstance(it, dict):
            for key in ("coin_id", "id"):
                if isinstance(it.get(key), int):
                    out.add(it[key])
                    break
    return out


# ================================================================ timing

def wait_until(target: datetime):
    """Просто ждёт момента target (без прогрева)."""
    while True:
        left = (target - datetime.now(ALMATY)).total_seconds()
        if left <= 0:
            return
        if left > 120:
            log(f"до старта {int(left)//60} мин {int(left)%60} сек")
            time.sleep(min(30, left - 120))
        elif left > 30:
            time.sleep(1)
        elif left > 2:
            time.sleep(0.2)
        else:
            time.sleep(0.02)


def preflight() -> bool:
    """Проверяет, что публичный API отвечает и отдаёт каталог."""
    t0 = time.time()
    try:
        coins = catalogue()
        ms = (time.time() - t0) * 1000
        if not coins:
            log(f"прогрев: каталог ответил, но пуст ({ms:.0f} мс)")
            return False
        log(f"прогрев: API отвечает — {len(coins)} монет за {ms:.0f} мс")
    except Exception as e:
        log(f"прогрев: ОШИБКА каталога — {e}")
        return False

    wh = working_hours()
    if wh:
        log(f"прогрев: магазин status={wh.get('status')} "
            f"окно {wh.get('start_time', '?')}–{wh.get('close_time', '?')}")
    else:
        log("прогрев: working-hours недоступен (не критично)")

    soon = soon_on_sale_ids()
    log(f"прогрев: анонсов soon-on-sale — {len(soon)}"
        + (f" ids={sorted(soon)}" if soon else ""))

    in_stock = [c for c in coins if (c.get("quantity") or 0) > 0]
    log(f"прогрев: монет с остатком прямо сейчас — {len(in_stock)}")
    return True


def countdown(target: datetime, preflight_sec: int):
    """
    Ждёт target, но за preflight_sec секунд до старта делает прогрев API,
    затем продолжает ждать вплотную к старту.
    """
    warm_at = target - timedelta(seconds=max(0, preflight_sec))
    warmed = False

    while True:
        now = datetime.now(ALMATY)
        left = (target - now).total_seconds()

        if not warmed and (now >= warm_at or left <= 0):
            log(f"=== ПРОГРЕВ (за {int(max(0, left))} сек до старта) ===")
            ok = preflight()
            log("=== ПРОГРЕВ: " + ("ГОТОВ" if ok else "ЕСТЬ ПРОБЛЕМЫ (см. выше)") + " ===")
            notify("kazcoins — прогрев",
                   "Готов к старту" if ok else "Прогрев выявил проблему, проверьте лог")
            warmed = True
            continue

        if left <= 0:
            return
        if left > 120:
            log(f"до старта {int(left)//60} мин {int(left)%60} сек")
            time.sleep(min(30, left - 120))
        elif left > 30:
            time.sleep(1)
        elif left > 2:
            time.sleep(0.2)
        else:
            time.sleep(0.02)


# ================================================================ rarity

def is_rare(coin: dict, today: str, soon: set[int], max_age_days: int) -> bool:
    """Редкая = есть остаток И выполнено хотя бы одно условие."""
    if coin.get("is_active") != 1:
        return False
    if (coin.get("quantity") or 0) <= 0:
        return False

    cid = coin.get("id")
    if isinstance(cid, int) and cid in soon:
        return True
    if coin.get("prod_date") == today:
        return True
    if coin.get("is_sale_mobile_app_only") == 1:
        return True

    # выпущена недавно (по умолчанию за последние 4000 дней = ~11 лет,
    # т.е. фактически «все»; срок уменьшается --max-age-days)
    prod = coin.get("prod_date")
    if prod:
        try:
            pd = datetime.strptime(prod, "%Y-%m-%d").replace(tzinfo=ALMATY)
            if (datetime.now(ALMATY) - pd).days <= max_age_days:
                return True
        except Exception:
            pass
    return False


def release_sort_key(coin: dict) -> str:
    """Ключ сортировки по дате выпуска: новые сверху (YYYY-MM-DD сортируется лексикографически)."""
    return str(coin.get("prod_date") or "0000-00-00")


def matches_text(coin: dict, watched_id: int | None, needles: list[str]) -> bool:
    if watched_id is not None:
        return coin.get("id") == watched_id
    if not needles:
        return True
    name = (coin.get("name") or "").lower()
    return any(n in name for n in needles)


# ================================================================ browser

def make_context(p, profile: str, channel: str):
    kwargs = dict(
        user_data_dir=profile,
        headless=False,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
        ],
        no_viewport=True,
    )
    if channel:
        kwargs["channel"] = channel
    log(f"запускаю Chrome, профиль: {profile}")
    return p.chromium.launch_persistent_context(**kwargs)


def logged_in(ctx) -> bool:
    for c in ctx.cookies(SITE):
        if c.get("name") in ("access_token", "refresh_token") and c.get("value"):
            return True
    return False


def browser_sanity(page) -> bool:
    """Проверяет, что сайт открывается и на странице есть признаки корзины."""
    try:
        t0 = time.time()
        page.goto(f"{SITE}/en/catalog", wait_until="domcontentloaded", timeout=30000)
        ms = (time.time() - t0) * 1000
        try:
            title = page.title()[:40]
        except Exception:
            title = ""
        has_cart = page.locator("text=/корзин|cart|себет/i").count() > 0
        log(f"проверка страницы: открылась за {ms:.0f} мс, "
            f"title='{title}', признаки корзины={has_cart}")
        return True
    except Exception as e:
        log(f"проверка страницы: ОШИБКА — {e}")
        return False


def click_by_text(page, patterns: list[str]) -> bool:
    for pat in patterns:
        for kind in ("button", "text"):
            try:
                loc = (page.get_by_role("button", name=pat) if kind == "button"
                       else page.get_by_text(pat))
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    return True
            except Exception:
                pass
    return False


def read_limit(page) -> int | None:
    """Ищет на странице текст вида 'Limit N pcs.' / 'Лимит N шт'."""
    try:
        body = page.inner_text("body", timeout=3000)
    except Exception:
        return None
    for pat in (r"Limit\s+(\d+)\s*pcs", r"Лимит\s*(\d+)\s*шт", r"Шектеу\s*(\d+)"):
        m = re.search(pat, body, re.I)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                pass
    return None


def set_quantity(page, want: int) -> int:
    """Жмёт «+» в модалке, пока не наберёт want. Возвращает сколько вышло."""
    if want <= 1:
        return 1
    got = 1
    plus = page.locator("button").filter(has_text="+")
    for _ in range(want - 1):
        try:
            if plus.count() == 0:
                break
            plus.first.click(timeout=1500)
            got += 1
            page.wait_for_timeout(250)
        except Exception:
            break
    return got


def get_branch_rows(page) -> list[dict]:
    """
    Возвращает строки филиалов из модалки: [{name, text, has_plus, plus}].
    Пробует несколько стратегий: antd-таблица → div-список → любые строки.
    """
    rows: list[dict] = []
    scopes = []
    try:
        modal = page.locator(".ant-modal").last
        if modal.count() > 0:
            scopes.append(modal)
    except Exception:
        pass
    scopes.append(page)

    for scope in scopes:
        for sel in ("tbody tr", ".branch-row", "[class*='branch'] > div", "ul li"):
            try:
                trs = scope.locator(sel)
                n = trs.count()
                if n == 0:
                    continue
                for i in range(n):
                    try:
                        tr = trs.nth(i)
                        txt = tr.inner_text(timeout=800).strip()
                        if not txt or len(txt) > 200:
                            continue
                        plus = tr.locator("button").filter(has_text="+")
                        rows.append({
                            "index": i,
                            "text": txt,
                            "name": txt.split("\n")[0].strip(),
                            "has_plus": plus.count() > 0,
                            "plus": plus,
                        })
                    except Exception:
                        continue
                if rows:
                    log(f"модалка филиалов: найдено {len(rows)} строк через {sel!r}")
                    return rows
            except Exception:
                continue
    return rows


def get_branches_from_modal(page) -> list[dict]:
    """Совместимость: старое имя."""
    return get_branch_rows(page)


def choose_first_available_branch(page, branch_name: str | None = None) -> str | None:
    """
    В модалке выбора филиала:
      - если branch_name задан — ищет его;
      - иначе берёт ПЕРВЫЙ с кнопкой «+».
    Жмёт «+» один раз. Возвращает название выбранного филиала.
    """
    rows = get_branches_from_modal(page)
    if not rows:
        log("модалка филиалов: строк не найдено")
        return None

    target = None
    if branch_name:
        want = branch_name.lower()
        for r in rows:
            if want in r["text"].lower() and r["has_plus"]:
                target = r
                break
        if target is None:
            log(f"филиал {branch_name!r} не найден среди доступных")
            return None
    else:
        for r in rows:
            if r["has_plus"]:
                target = r
                break

    if target is None:
        names = ", ".join(r.get("name", "?") for r in rows[:6])
        log(f"модалка филиалов: нет кнопки «+» ни в одной строке. Строки: {names}")
        return None

    try:
        target["plus"].first.click(timeout=3000)
    except Exception as e:
        log(f"не удалось нажать «+»: {e}")
        return None

    # первая строка текста — обычно название филиала
    name = target["text"].split("\n")[0].strip()
    log(f"выбран филиал: {name!r}")
    return name


def detect_branch_modal(page) -> bool:
    """Есть ли на странице открытая модалка выбора филиала (несколько стратегий)."""
    for sel in (".ant-modal-wrap:visible", ".ant-modal", "[role=dialog]",
                ".ant-drawer-content"):
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue
    # fallback: видимая таблица с филиалами
    try:
        if page.locator("tbody tr").count() >= 2:
            return True
    except Exception:
        pass
    return False


def click_modal_submit(page) -> bool:
    """
    Нажимает кнопку отправки в футере модалки выбора филиала.
    На сайте это 'Add to cart' (Ant Design modal footer).
    """
    # 1) прицельно в футере модалки
    for sel in (".ant-modal-footer button.ant-btn-primary",
                ".ant-modal-footer button",
                ".ant-modal .ant-btn-primary"):
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                for i in range(loc.count()):
                    b = loc.nth(i)
                    try:
                        if not b.is_visible():
                            continue
                        txt = b.inner_text(timeout=800).strip().lower()
                    except Exception:
                        continue
                    if any(k in txt for k in ("add", "добав", "қос", "подтверд", "ok")):
                        b.click(timeout=5000)
                        log(f"нажата кнопка подтверждения: {txt!r}")
                        return True
                # если текст не распознали, но футер единственный primary — жмём его
                if "footer" in sel:
                    loc.first.click(timeout=5000)
                    log("нажата primary-кнопка футера (текст не распознан)")
                    return True
        except Exception:
            continue

    # 2) текстом
    return click_by_text(page, [
        "Add to cart", "Add To Basket", "Добавить в корзину",
        "Добавить", "Қосу", "Подтвердить",
    ])


def wait_add_success(page, timeout_s: int = 25) -> tuple[bool, str]:
    """
    Ждёт признака, что монета реально добавлена:
      - переход на /checkout
      - закрылась модалка
      - появился тост 'successfully added'
    Возвращает (успех, признак).
    """
    end = time.time() + timeout_s
    captcha_notified = False
    while time.time() < end:
        if "checkout" in page.url:
            return True, "переход на /checkout"
        if has_visible_captcha(page):
            if not captcha_notified:
                log(">>> видна reCAPTCHA v2 — нажмите галочку в браузере <<<")
                notify("kazcoins", "Нажмите галочку reCAPTCHA в браузере!")
                captcha_notified = True
        # модалка закрылась = успех
        try:
            if page.locator(".ant-modal-wrap:visible, .ant-modal").count() == 0:
                return True, "модалка закрылась"
        except Exception:
            pass
        # тост об успехе
        try:
            if page.locator("text=/successfully added|успешно добавлен/i").count() > 0:
                return True, "тост 'successfully added'"
        except Exception:
            pass
        page.wait_for_timeout(500)
    return False, ""


def has_visible_captcha(page) -> bool:
    """
    True ТОЛЬКО если на экране реально видна интерактивная reCAPTCHA v2.
    Обычный v3-бейдж (невидимый iframe) НЕ считается.
    """
    # сам чекбокс v2
    try:
        anchor = page.locator("#recaptcha-anchor")
        if anchor.count() > 0 and anchor.first.is_visible():
            return True
    except Exception:
        pass
    # iframe-челлендж v2 (bframe) — видимый
    try:
        frames = page.locator("iframe[title='recaptcha challenge expires in two minutes'], "
                              "iframe[src*='recaptcha/api2/bframe']")
        if frames.count() > 0 and frames.first.is_visible():
            return True
    except Exception:
        pass
    # модалка-челлендж от Google
    try:
        if page.locator("div.rc-imageselect").count() > 0:
            return True
    except Exception:
        pass
    return False


def add_to_cart(page, coin: dict, want_qty: int, add_timeout_s: int = 40,
                branch_name: str | None = None,
                remember_branch=None) -> tuple[int, str | None]:
    """Добавляет монету. Возвращает (кол-во, название филиала). (0, None) = не вышло."""
    url = f"{SITE}/en/catalog/{coin['id']}"
    log("открываю", url)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        log("не открылась страница:", e)
        return (0, None)
    page.wait_for_timeout(1200)

    limit = read_limit(page)
    if limit is not None:
        log(f"лимит на сайте: {limit} шт.")
        if limit <= 0:
            log("лимит 0 или исчерпан — пропускаю")
            return (0, None)
        want_qty = min(want_qty, limit)
    want_qty = max(1, want_qty)

    add_patterns = [
        "To Basket", "В корзину", "To basket",
        "Buy now", "Купить сейчас", "Сатып алу",
        "Себетке", "Себетке қосу", "Корзинаға",
    ]
    if not click_by_text(page, add_patterns):
        log("КНОПКА НЕ НАЙДЕНА — смотрите браузер и добавьте вручную")
        notify("kazcoins", "Кнопка не найдена. Добавьте монету вручную!")
        return (0, None)

    # ждём модалку выбора филиала
    page.wait_for_timeout(2000)

    modal_open = detect_branch_modal(page)
    chosen_branch = None
    if modal_open:
        chosen_branch = choose_first_available_branch(page, branch_name)
        if chosen_branch and remember_branch:
            remember_branch(chosen_branch)
        if chosen_branch is None:
            log("не удалось выбрать филиал — пропускаю эту монету")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return (0, None)
        page.wait_for_timeout(600)
        got = 1
        # если хотим больше одной — жмём + ещё (want_qty - 1) раз в той же строке
        if want_qty > 1 and chosen_branch:
            for r in get_branch_rows(page):
                if r.get("name") == chosen_branch and r["has_plus"]:
                    for _ in range(want_qty - 1):
                        try:
                            r["plus"].first.click(timeout=1500)
                            got += 1
                            page.wait_for_timeout(250)
                        except Exception:
                            break
                    break
    else:
        got = set_quantity(page, want_qty)

    # --- нажимаем кнопку подтверждения в футере модалки ---
    if modal_open:
        if not click_modal_submit(page):
            log("кнопка 'Add to cart' в модалке не найдена")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return (0, None)
    else:
        click_by_text(page, [
            "Add To Basket", "Добавить в корзину", "Добавить",
            "Add to cart", "Қосу", "Подтвердить",
        ])

    # --- ждём признака успеха: тост / закрытие модалки / переход ---
    ok, how = wait_add_success(page, add_timeout_s)
    if ok:
        log(f"добавлено (×{got}), признак: {how}")
        return (got, chosen_branch)

    log("подтверждение не сработало")
    return (0, None)


# ================================================================ main loop

def default_profile() -> str | None:
    if sys.platform.startswith("win"):
        return os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Google/Chrome")
    return None


def parse_args():
    ap = argparse.ArgumentParser(description="kazcoins sniper")
    ap.add_argument("--watch", nargs="*", default=[],
                    help="подстроки названий: --watch FIFA Olympic")
    ap.add_argument("--watch-id", type=int, default=None, help="конкретный id монеты")
    ap.add_argument("--rare-only", action="store_true", default=True,
                    help="только редкие (по умолчанию ВКЛ). Отключить: --no-rare-only")
    ap.add_argument("--no-rare-only", dest="rare_only", action="store_false",
                    help="брать любую монету с остатком")
    ap.add_argument("--max-age-days", type=int, default=4000,
                    help="считать редкой монету, выпущенную за последние N дней (по умолчанию 4000 = все)")
    ap.add_argument("--top", type=int, default=5,
                    help="брать только первые N монет (новые к старым по дате выпуска)")
    ap.add_argument("--qty", default="1", choices=["1", "max"],
                    help="сколько брать каждой: 1 (по умолчанию) или max (до лимита)")
    ap.add_argument("--at", default="10:00", help="старт по Астане, ЧЧ:ММ")
    ap.add_argument("--interval-ms", type=int, default=1200,
                    help="интервал опроса каталога")
    ap.add_argument("--max-minutes", type=int, default=180,
                    help="сколько минут работать после старта")
    ap.add_argument("--profile", default=None, help="путь к профилю Chrome")
    ap.add_argument("--copy-profile", action="store_true",
                    help="работать на копии профиля (Chrome можно не закрывать)")
    ap.add_argument("--channel", default="chrome", help="chrome / msedge / ''")
    ap.add_argument("--browser-only", action="store_true",
                    help="открыть браузер и ждать, ничего не делать")
    ap.add_argument("--dry-run", action="store_true",
                    help="ничего не кликать, только показывать находки")
    ap.add_argument("--no-wait", action="store_true", help="не ждать --at, начать сразу")
    ap.add_argument("--preflight-sec", type=int, default=180,
                    help="за сколько секунд до старта прогреть API (по умолчанию 180)")
    ap.add_argument("--skip-preflight", action="store_true",
                    help="не делать прогрев перед стартом")
    ap.add_argument("--branch", default=None,
                    help="название конкретного филиала (например 'Astana')")
    ap.add_argument("--branch-mode", choices=["one", "any"], default="one",
                    help="one (по умолчанию) = все монеты с ОДНОГО филиала, "
                         "чтобы корзину можно было оплатить; "
                         "any = каждый филиал отдельно (корзина может не оплатиться)")
    return ap.parse_args()


def resolve_profile(args) -> str:
    profile = args.profile or default_profile()
    if not profile:
        log("не знаю профиль по умолчанию, укажите --profile")
        sys.exit(1)
    profile = os.path.expanduser(profile)

    if args.copy_profile:
        import shutil
        dst = os.path.join(os.path.expanduser("~"), "kazcoins-chrome-profile")
        if not os.path.isdir(dst):
            log("копирую профиль", profile, "->", dst)
            try:
                shutil.copytree(profile, dst, ignore=shutil.ignore_patterns(
                    "Cache", "Code Cache", "GPUCache", "ShaderCache", "Service Worker"))
            except Exception as e:
                log(f"не удалось скопировать профиль: {e}")
                log("варианты: (1) закрыть Chrome и запустить без --copy-profile,")
                log("         (2) вручную скопировать папку профиля в:", dst)
                sys.exit(3)
        profile = dst
    return profile


def wait_for_login(ctx) -> bool:
    log("жду логина через ЭЦП... (войдите в браузере, если ещё не вошли)")
    last_prompt = 0.0
    for _ in range(600):
        if logged_in(ctx):
            log("логин обнаружен")
            return True
        if time.time() - last_prompt > 60:
            last_prompt = time.time()
            log("...всё ещё жду логина")
        time.sleep(1)
    log("логин не обнаружен — продолжаю, но покупка может не сработать")
    notify("kazcoins", "Логин не обнаружен. Войдите через ЭЦП!")
    return False


def process_queue(page, pending: list[dict], done_ids: set[int],
                  qty_mode: str, dry_run: bool,
                  state: dict | None = None,
                  branch_mode: str = "one") -> int:
    """
    Добавляет всё, что в очереди. Возвращает число успешно добавленных монет.

    state — общее состояние между тиками: {'branch': <название выбранного филиала>}.
    ВСЕ монеты кладутся в ОДИН филиал, иначе корзину нельзя оплатить
    (сайт формирует разные заказы для разных филиалов).
    """
    if state is None:
        state = {}
    added = 0

    while pending:
        c = pending[0]
        if c.get("id") in done_ids:
            pending.pop(0)
            continue

        want = 1 if qty_mode == "1" else (c.get("quantity") or 1)

        if dry_run:
            br = state.get('branch') or ('любой' if branch_mode == 'any' else 'первый доступный')
            log(f"[dry-run] добавил бы #{c['id']} ×{want} (филиал: {br})")
            done_ids.add(c["id"])
            pending.pop(0)
            continue

        def _remember(name: str):
            # В режиме "one" фиксируем филиал сразу, даже если добавление провалится,
            # чтобы все следующие монеты шли в тот же филиал.
            if branch_mode == "one" and not state.get("branch"):
                state["branch"] = name
                log(f"ФИЛИАЛ ЗАФИКСИРОВАН: {name!r} — все монеты кладём только туда")

        # В режиме "any" филиал каждый раз выбирается заново (None = первый доступный)
        forced_branch = state.get("branch") if branch_mode == "one" else None
        got, used_branch = add_to_cart(page, c, want,
                                       branch_name=forced_branch,
                                       remember_branch=_remember)
        if branch_mode == "any" and used_branch:
            log(f"монета #{c['id']} -> филиал {used_branch!r} (режим any)")
        if got > 0:
            added += 1
            done_ids.add(c["id"])
            pending.pop(0)
            br = used_branch or state.get('branch') or '?'
            notify("kazcoins — в корзине",
                   f"{c['name']} ×{got}. Филиал: {br}. Оплачивай — 15 минут!")
            log(f"в корзине: #{c['id']} ×{got}. Осталось в очереди: {len(pending)}")
            if pending:
                try:
                    page.goto(f"{SITE}/en/catalog",
                              wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass
                page.wait_for_timeout(800)
        else:
            log(f"не удалось добавить #{c['id']}, пропускаю")
            done_ids.add(c["id"])
            pending.pop(0)

    return added


def main_loop(page, args) -> int:
    needles = [n.lower() for n in args.watch]
    today = datetime.now(ALMATY).strftime("%Y-%m-%d")
    soon = soon_on_sale_ids()
    if soon:
        log("анонсированы (soon-on-sale):", sorted(soon))

    pending: list[dict] = []
    done_ids: set[int] = set()
    state: dict = {"branch": args.branch}
    started = time.time()
    last_wh = 0.0
    added_total = 0

    log(f"начинаю опрос каталога (interval={args.interval_ms}ms, max {args.max_minutes} мин)")
    if args.branch:
        log(f"режим филиала: ONE, задан вручную {args.branch!r}")
    elif args.branch_mode == "one":
        log("режим филиала: ONE — первый доступный филиал фиксируется для ВСЕХ монет")
    else:
        log("режим филиала: ANY — каждая монета идёт в свой первый доступный филиал")

    while time.time() - started < args.max_minutes * 60:
        # раз в 30 сек: часы работы + обновить анонс
        if time.time() - last_wh > 30:
            last_wh = time.time()
            wh = working_hours()
            if wh and wh.get("status"):
                log("магазин открыт, ищу...")
            else:
                log("магазин закрыт (status=false), жду...")
            new_soon = soon_on_sale_ids()
            if new_soon != soon:
                soon = new_soon
                if soon:
                    log("анонс обновился:", sorted(soon))

        try:
            coins = catalogue()
        except Exception as e:
            log("ошибка каталога:", e)
            time.sleep(2)
            continue

        # --top — лимит НА ВЕСЬ ЗАПУСК, а не на каждый тик
        already_taken = len(done_ids)          # взятые (в корзине или пропущенные)
        already_queued = len(pending)          # стоят в очереди
        slots_left = args.top - already_taken - already_queued

        if slots_left <= 0:
            # лимит исчерпан — новых не берём
            pass
        else:
            candidates = []
            for c in coins:
                if c.get("id") in done_ids:
                    continue
                if not matches_text(c, args.watch_id, needles):
                    continue
                if args.rare_only:
                    if not is_rare(c, today, soon, args.max_age_days):
                        continue
                else:
                    if (c.get("quantity") or 0) <= 0 or c.get("is_active") != 1:
                        continue
                candidates.append(c)

            # 1) новые к старым по дате выпуска
            candidates.sort(key=release_sort_key, reverse=True)
            # 2) берём только оставшиеся слоты
            candidates = candidates[:slots_left]

            queued = {c["id"] for c in pending}
            for c in candidates:
                if c["id"] not in queued:
                    pending.append(c)
            # очередь тоже держим в порядке «новые сверху»
            pending.sort(key=release_sort_key, reverse=True)

            if candidates:
                for c in candidates:
                    log(f"НАЙДЕНА редкая #{c['id']} {c['name']} "
                        f"date={c.get('prod_date')} qty={c.get('quantity')} "
                        f"circ={c.get('circulation')} price={c.get('price')}")
                notify("kazcoins — редкая монета",
                       ", ".join(f"#{c['id']}" for c in candidates))

            added_total += process_queue(page, pending, done_ids,
                                         args.qty, args.dry_run, state)

        # всё взято — дальше искать бессмысленно
        if args.top > 0 and len(done_ids) >= args.top and not pending:
            log(f"лимит --top {args.top} достигнут (взято {len(done_ids)}), останавливаюсь")
            break

        jitter = 1 + random.uniform(0.0, 0.3)
        time.sleep(max(0.3, args.interval_ms / 1000 * jitter))

    return added_total


def main():
    args = parse_args()
    profile = resolve_profile(args)

    hh, mm = [int(x) for x in args.at.split(":")]
    now = datetime.now(ALMATY)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target < now and not args.no_wait:
        target += timedelta(days=1)

    log(f"время сейчас: {now:%H:%M:%S} Almaty, "
        f"старт: {target:%Y-%m-%d %H:%M:%S} Almaty")
    log(f"режим: rare_only={args.rare_only}, qty={args.qty}, "
        f"max_age_days={args.max_age_days}, top={args.top} (новые к старым)")

    if not args.no_wait:
        if args.skip_preflight:
            wait_until(target)
        else:
            countdown(target, args.preflight_sec)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = make_context(p, profile, args.channel or None)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        try:
            page.goto(f"{SITE}/en", wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass

        wait_for_login(ctx)

        # прогрев после логина — только если не грели до старта
        if not args.skip_preflight and args.no_wait and not args.dry_run:
            log("=== ПРОГРЕВ после логина ===")
            preflight()
            log("=== ПРОГРЕВ: готов ===")

        if not args.dry_run:
            log("=== ПРОГРЕВ браузера ===")
            ok = browser_sanity(page)
            log("=== ПРОГРЕВ браузера: " + ("ОК" if ok else "ПРОБЛЕМА") + " ===")
            if not ok:
                notify("kazcoins",
                       "Страница сайта не открывается — проверьте интернет/Chrome")

        if args.browser_only:
            log("режим --browser-only: браузер открыт, ждём закрытия окна")
            try:
                page.wait_for_event("close", timeout=0)
            except Exception:
                pass
            ctx.close()
            return

        added_total = main_loop(page, args)

        log(f"время вышло. Добавлено монет: {added_total}")
        if added_total:
            notify("kazcoins — готово",
                   f"В корзине {added_total} позиций. Оформи и оплати.")
            log("оставляю браузер открытым — оформите и оплатите вручную")
            try:
                page.wait_for_event("close", timeout=0)
            except Exception:
                pass
        ctx.close()


if __name__ == "__main__":
    main()
