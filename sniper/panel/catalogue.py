"""Каталог для блока «Подходят сейчас»: с сайта, а если он молчит, последний сохранённый."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

from kazbot import api
from kazbot.osutil import home
from kazbot.plan import BY_STOCK, Plan, arrange, make, wanted
from kazbot.schedule import now_almaty
from kazbot.selection import pick, reject_reason

from .settings import Settings

MIN_GAP_S = 60
PROBLEMS = {
    "site_down": "Сайт магазина сейчас недоступен. Интернет у вас работает",
    "offline": "Нет подключения к интернету",
}


class Catalogue:
    def __init__(self):
        self.coins: list[dict] = []
        self.soon: set[int] = set()
        self.cities: list[str] = []
        self.at: datetime | None = None
        self.hours: dict | None = None      # часы работы, как их отдаёт сайт
        self.site: str = "unknown"          # unknown | ok | site_down | offline
        self.stock: dict[int, dict[str, int]] = {}
        self._asked: tuple = (None, set())  # (каталог, про какие монеты из него уже спросили)
        self._tried = 0.0
        self._file = home() / "catalogue.json"
        try:
            d = json.loads(self._file.read_text(encoding="utf-8"))
            self.at = datetime.fromisoformat(d["at"])
            self.coins = [c for c in d["coins"] if isinstance(c, dict)]
            self.soon, self.cities = set(d["soon"]), list(d["cities"])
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
        self.cities = api.cities() or self.cities
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"at": self.at.isoformat(), "coins": coins, "soon": sorted(self.soon),
                                   "cities": self.cities}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._file)
        return True

    def matches(self, s: Settings) -> list[dict]:
        """Что подходит под настройки, даже если монеты сейчас нет в наличии."""
        good = pick(self.coins, s.to_filter(), now_almaty().date(), self.soon, need_stock=False)
        return arrange(good, s.order, lambda c: wanted(c, s.qty == "max", {}))[:s.top]

    def _in_stock(self, s: Settings) -> list[dict]:
        return pick(self.coins, s.to_filter(), now_almaty().date(), self.soon)

    def learn(self, s: Settings):
        """Узнаёт для теста, в каких филиалах есть монеты. Про одну монету один раз за каталог."""
        if self.site != "ok" or s.branch_mode not in BY_STOCK:
            return
        if self._asked[0] != self.at:
            self._asked = self.at, set()
            self.stock.clear()
        new = [c["id"] for c in self._in_stock(s) if c["id"] not in self._asked[1]]
        self.stock.update(api.ask_all(api.branch_stock, new))
        self._asked[1].update(new)

    def rehearsal(self, s: Settings) -> tuple[Plan, list[tuple[dict, str]]]:
        """(что бот добавил бы прямо сейчас, [(монета, почему нет)])."""
        flt, today = s.to_filter(), now_almaty().date()
        plan = make(self._in_stock(s), s.order, s.top, s.qty == "max",
                    "one" if s.branch_mode == "fixed" else s.branch_mode, s.budget, stock=self.stock)
        taken = {x.coin["id"] for x in plan.steps}
        rest = [(c, reject_reason(c, flt, today, self.soon) or plan.left.get(c["id"], "не вошла в расчёт"))
                for c in self.coins if c.get("id") not in taken]
        rest.sort(key=lambda x: str(x[0].get("prod_date") or ""), reverse=True)
        return plan, rest

