"""Каталог для блока «Подходят сейчас»: с сайта, а если он молчит, последний сохранённый."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

from kazbot import api
from kazbot.osutil import home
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
        self.site: str = "unknown"          # unknown | ok | site_down | offline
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
        return pick(self.coins, s.to_filter(), now_almaty().date(), self.soon, s.top, need_stock=False)

    def rehearsal(self, s: Settings) -> tuple[list[dict], list[tuple[dict, str]]]:
        """(что бот добавил бы прямо сейчас, [(монета, почему нет)])."""
        flt, today = s.to_filter(), now_almaty().date()
        good = pick(self.coins, flt, today, self.soon, s.top)
        taken = {c["id"] for c in good}
        rest = [(c, reject_reason(c, flt, today, self.soon) or f"хватит {s.top}, эта уже лишняя")
                for c in self.coins if c.get("id") not in taken]
        rest.sort(key=lambda x: str(x[0].get("prod_date") or ""), reverse=True)
        return good, rest
