"""Публичный API магазина: каталог, часы работы, анонсы. Вход не нужен."""

from __future__ import annotations

import json
import os
import socket
import ssl
import urllib.error
import urllib.request

API = os.environ.get("KAZCOINS_API", "https://api-kazcoins.nationalbank.kz").rstrip("/")
SITE = os.environ.get("KAZCOINS_SITE", "https://kazcoins.nationalbank.kz").rstrip("/")

# Python с python.org на macOS не видит системные сертификаты, поэтому certifi.
try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:
    _SSL_CTX = ssl.create_default_context()


def api_get(path: str, timeout: float = 10.0):
    req = urllib.request.Request(API + path, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as r:
        return json.loads(r.read().decode("utf-8"))


def try_api_get(path: str):
    try:
        return api_get(path)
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
    j = try_api_get("/api/working-hours")
    data = j.get("data") if isinstance(j, dict) else None
    return data if isinstance(data, dict) else None


def soon_on_sale_ids() -> set[int]:
    out: set[int] = set()
    for it in _items(try_api_get("/api/release-plans/soon-on-sale")):
        if isinstance(it, dict):
            for key in ("coin_id", "id"):
                if isinstance(it.get(key), int):
                    out.add(it[key])
                    break
    return out


def cities() -> list[str]:
    names = [it.get("name") for it in _items(try_api_get("/api/cities")) if isinstance(it, dict)]
    return sorted({n for n in names if isinstance(n, str) and n})


def order_limit(coin_id: int) -> int | None:
    """Сколько штук монеты можно взять одному человеку."""
    j = try_api_get(f"/api/cart/v2/calculate/order/limit/{coin_id}")
    data = j.get("data") if isinstance(j, dict) else None
    n = data.get("limit") if isinstance(data, dict) else None
    return n if isinstance(n, int) else None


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
