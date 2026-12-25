"""Публичный API магазина: каталог, часы работы, анонсы. Вход не нужен."""

from __future__ import annotations

import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .schedule import trust_shop

ASK_AT_ONCE = 4                         # больше одновременных запросов сайту не шлём
API = os.environ.get("KAZCOINS_API", "https://api-kazcoins.nationalbank.kz").rstrip("/")
SITE = os.environ.get("KAZCOINS_SITE", "https://kazcoins.nationalbank.kz").rstrip("/")

# Python с python.org на macOS не видит системные сертификаты, поэтому certifi.
try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:
    _SSL_CTX = ssl.create_default_context()


def api_get(path: str, timeout: float = 10.0, **headers):
    req = urllib.request.Request(API + path, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json", **headers,
    })
    asked = time.time()
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as r:
        if not r.headers.get("Age"):            # ответ из кеша несёт старое время
            trust_shop(r.headers.get("Date"), asked, time.time())
        return json.loads(r.read().decode("utf-8"))


def try_api_get(path: str, **headers):
    try:
        return api_get(path, **headers)
    except Exception:
        return None


def catalogue() -> list[dict]:
    j = api_get("/api/catalogue?page=1&size=100&is_sale=1")
    return [c for c in (j.get("content") or []) if isinstance(c, dict)]


def _items(j) -> list:
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        return j.get("data") or j.get("content") or []
    return []


def working_hours() -> dict | None:
    j = try_api_get("/api/working-hours", **{"Accept-Language": "ru"})     # язык объявления
    data = j.get("data") if isinstance(j, dict) else None
    return data if isinstance(data, dict) else None


def is_open(hours: dict | None) -> bool:
    """Магазин продаёт? Если сайт не ответил, считаем, что да: проверит сама страница."""
    return hours is None or bool(hours.get("status"))


def soon_on_sale_ids() -> set[int]:
    out: set[int] = set()
    for it in _items(try_api_get("/api/release-plans/soon-on-sale")):
        if isinstance(it, dict):
            for key in ("coin_id", "id"):
                if isinstance(it.get(key), int):
                    out.add(it[key])
                    break
    return out


COUNT_KEYS = ("quantity", "count", "available", "balance", "remains", "amount")
NAME_KEYS = ("branch_name", "branch", "name", "name_", "title")


def _first(d: dict, keys):
    return next((d[k] for k in keys if d.get(k) is not None), None)


def _whole(v) -> int | None:
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v)
    return v if type(v) is int and v >= 0 else None


def read_branches(data) -> dict[str, int] | None:
    """{филиал: штук} из ответа сайта. Точный вид ответа не описан, поэтому понимает
    несколько. None, если ответ незнакомый: гадать нельзя, от этого зависит покупка."""
    if isinstance(data, dict):
        inner = _first(data, ("branches", "branch_quantity", "content", "items", "data", "quantity"))
        if isinstance(inner, (list, dict)):
            return read_branches(inner)
        if data and not set(data) & {*COUNT_KEYS, *NAME_KEYS, "id"} \
                and all(type(v) is int and v >= 0 for v in data.values()):
            return dict(data)
        return None
    if not isinstance(data, list) or not data:
        return None
    out: dict[str, int] = {}
    for it in data:
        name = _first(it, NAME_KEYS) if isinstance(it, dict) else None
        if isinstance(name, dict):
            name = _first(name, ("name", "name_", "title"))
        n = _whole(_first(it, COUNT_KEYS)) if isinstance(it, dict) else None
        if not isinstance(name, str) or not name.strip() or n is None:
            return None
        out[name.strip()] = out.get(name.strip(), 0) + n
    return out


def branch_stock(coin_id: int) -> dict[str, int] | None:
    """В каких филиалах есть монета. None, если узнать не удалось. Без входа сайт
    вместо числа штук отдаёт 1 («есть») или 0."""
    j = try_api_get(f"/api/coin/{coin_id}")
    data = j.get("data") if isinstance(j, dict) else None
    return read_branches(data.get("branch_quantity")) if isinstance(data, dict) else None


def ask_all(fn, ids, wait_s: float = 20, tick=lambda: time.sleep(0.05)) -> dict:
    """{номер: fn(номер)}, не больше 4 запросов сразу и не дольше wait_s. Пока ждёт, зовёт tick.
    Монеты, о которых сайт не ответил, в итог не попадают."""
    pool = ThreadPoolExecutor(ASK_AT_ONCE)
    jobs = {i: pool.submit(fn, i) for i in ids}
    end = time.time() + wait_s
    try:
        while time.time() < end and not all(j.done() for j in jobs.values()):
            tick()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    ready = {i: j for i, j in jobs.items() if j.done() and not j.cancelled() and not j.exception()}
    return {i: j.result() for i, j in ready.items() if j.result() is not None}


def _reachable(host: str, port: int = 443) -> bool:
    try:
        with socket.create_connection((host, port), timeout=4):
            return True
    except OSError:
        return False


def diagnose() -> str:
    """"ok", "site_down" (интернет есть, магазин не отвечает) или "offline"."""
    try:
        api_get("/api/working-hours", timeout=6)
        return "ok"
    except urllib.error.HTTPError:
        return "ok"          # сервер ответил, пусть и ошибкой
    except Exception:
        pass
    if _reachable("nationalbank.kz") or _reachable("1.1.1.1"):
        return "site_down"
    return "offline"
