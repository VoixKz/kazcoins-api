"""Каталог монет для пульта: с сайта, а если он молчит, последний сохранённый."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

from kazbot import api
from kazbot.osutil import home
from kazbot.plan import BY_STOCK, Plan, arrange, city, find_branch, make, number, usual_limit, wanted
from kazbot.schedule import now_almaty
from kazbot.selection import pick, reject_reason

from .settings import Settings

MIN_GAP_S = 60
# Так филиалы называет сайт. Новые добавятся сами, когда встретятся у монет.
BRANCHES = ("Akmola branch (Kokshetau)", "Aktobe branch", "Atyrau branch", "Branch in Zhetysu region (Taldykorgan)",
            "Central branch (Astana)", "East-Kazakhstan branch (Ust-Kamenogorsk)", "Karaganda branch",
            "Kostanay branch", "Kyzylorda branch", "Mangystau branch (Aktau)",
            "North-Kazakhstan branch (Petropavlovsk)", "Pavlodar branch", "Shymkent branch",
            "West-Kazakhstan branch (Uralsk)", "Zhambyl branch (Taraz)")
PROBLEMS = {
    "site_down": "Сайт магазина сейчас недоступен. Интернет у вас работает",
    "offline": "Нет подключения к интернету",
}


METALS = (("gold", "золото"), ("silver", "серебро"), ("tantalum", "тантал"), ("base metal", "недрагоценный металл"))


def metal(coin: dict) -> str:
    kind = coin.get("material_type")
    text = str((kind.get("name") if isinstance(kind, dict) else kind) or "").lower()
    return " и ".join(word for key, word in METALS if key in text)


def _searchable(coin: dict) -> str:
    alloy = coin.get("metal")
    alloy = alloy.get("name") if isinstance(alloy, dict) else alloy
    return f"{coin.get('name') or ''} #{coin['id']} {metal(coin)} {alloy or ''}".casefold()


class Catalogue:
    def __init__(self):
        self.coins: list[dict] = []
        self.soon: set[int] = set()
        self.branches: set[str] = set(BRANCHES)
        self.at: datetime | None = None
        self.hours: dict | None = None      # часы работы, как их отдаёт сайт
        self.site: str = "unknown"          # unknown | ok | site_down | offline
        self.limits: dict[int, int] = {}    # точные лимиты, которые бот увидел после входа
        self.stock: dict[int, dict[str, int]] = {}
        self._asked: tuple = (None, set())  # (каталог, про какие монеты из него уже спросили)
        self._tried = 0.0
        self._file = home() / "catalogue.json"
        try:
            d = json.loads(self._file.read_text(encoding="utf-8"))
            self.at = datetime.fromisoformat(d["at"])
            self.coins = [c for c in d["coins"] if isinstance(c, dict)]
            self.soon = set(d["soon"])
            self.branches |= set(d.get("branches", ()))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    @property
    def problem(self) -> str:
        return PROBLEMS.get(self.site, "")

    def look_hours(self):
        self.hours = api.working_hours() or self.hours

    def wait_s(self) -> int:
        """Сколько секунд до следующего разрешённого запроса."""
        return max(0, int(self._tried + MIN_GAP_S - time.time() + 0.99))

    def refresh(self) -> bool:
        """Запрашивает каталог, но не чаще раза в минуту."""
        if self.wait_s() > 0:
            return False
        self._tried = time.time()
        try:
            coins = api.catalogue()
        except Exception:
            self.site = api.diagnose()
            if self.site == "ok":
                self.site = "site_down"      # отвечает, но каталог не отдаёт
            return False
        self.site, self.coins, self.at = "ok", coins, now_almaty()
        self.soon = api.soon_on_sale_ids()
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"at": self.at.isoformat(), "coins": coins, "soon": sorted(self.soon),
                                   "branches": sorted(self.branches)}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._file)
        return True

    def matches(self, s: Settings) -> list[dict]:
        """Что подходит под настройки, даже если монеты сейчас нет в наличии."""
        good = pick(self.coins, s.to_filter(), now_almaty().date(), self.soon, need_stock=False)
        return arrange(good, s.order, lambda c: wanted(c, s.qty == "max", self.limits, s.asks()))[:s.most()]

    def limit(self, coin: dict) -> tuple[int, bool]:
        """(лимит на человека, точный ли он). Точный сайт показывает только после входа."""
        exact = self.limits.get(coin["id"])
        return (usual_limit(coin), False) if exact is None else (exact, True)

    def browse(self, words: str = "", show: str = "all", sort: str = "new", s: Settings | None = None):
        """Весь каталог для выбора: поиск по названию, номеру и металлу, отбор и порядок."""
        s = s or Settings()
        coins = [c for c in self.coins if isinstance(c.get("id"), int)]
        if show == "stock":
            coins = [c for c in coins if (c.get("quantity") or 0) > 0]
        elif show == "picked":
            coins = [c for c in coins if str(c["id"]) in s.picks]
        elif show == "fit":
            fit = {c["id"] for c in ([] if s.errors() else self.matches(s))}
            coins = [c for c in coins if c["id"] in fit]
        need = words.casefold().split()
        coins = [c for c in coins if all(w in _searchable(c) for w in need)]
        if sort == "name":
            return sorted(coins, key=lambda c: str(c.get("name") or "").casefold())
        if sort == "costly":
            return sorted(arrange(coins, "new"), key=lambda c: -(number(c.get("price")) or 0))
        return arrange(coins, sort)

    def _in_stock(self, s: Settings) -> list[dict]:
        return pick(self.coins, s.to_filter(), now_almaty().date(), self.soon)

    def learn(self, s: Settings):
        """Узнаёт для теста, в каких филиалах есть монеты. Про одну монету один раз за каталог."""
        if self.site != "ok" or s.branch_mode not in (*BY_STOCK, "fixed"):
            return
        if self._asked[0] != self.at:
            self._asked = self.at, set()
            self.stock.clear()
        new = [c["id"] for c in self._in_stock(s) if c["id"] not in self._asked[1]]
        self.stock.update(api.ask_all(api.branch_stock, new))
        self._asked[1].update(new)
        self.branches |= {name for stock in self.stock.values() for name in stock}

    def rehearsal(self, s: Settings) -> tuple[Plan, list[tuple[dict, str]]]:
        """(что бот добавил бы прямо сейчас, [(монета, почему нет)])."""
        flt, today = s.to_filter(), now_almaty().date()
        coins, away = self._in_stock(s), {}
        if s.branch_mode == "fixed":
            for c in coins:
                stock = self.stock.get(c["id"])
                if stock and not stock.get(find_branch(s.branch, list(stock))):
                    away[c["id"]] = f"нет в филиале «{city(s.branch)}»"
        plan = make([c for c in coins if c["id"] not in away], s.order, s.most(), s.qty == "max",
                    "one" if s.branch_mode == "fixed" else s.branch_mode, s.budget, self.limits,
                    self.stock, asks=s.asks())
        plan.left |= away
        taken = {x.coin["id"] for x in plan.steps}
        rest = [(c, reject_reason(c, flt, today, self.soon) or plan.left.get(c["id"], "не вошла в расчёт"))
                for c in self.coins if c.get("id") not in taken and (not flt.ids or c.get("id") in flt.ids)]
        rest.sort(key=lambda x: str(x[0].get("prod_date") or ""), reverse=True)
        return plan, rest

