"""Настройки пульта: значения, проверка, перевод во флаги бота, хранение и пресеты."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from kazbot.osutil import default_profile
from kazbot.plan import ORDERS
from kazbot.schedule import minutes_between, parse_at
from kazbot.selection import Filter


@dataclass
class Settings:
    mode: str = "rare"              # rare (по дате) | mintage | name | id | any
    max_age_days: int = 4000
    max_mintage: int = 1000
    watch: str = ""                 # через запятую
    watch_id: int | None = None
    include_app_only: bool = False
    order: str = "new"              # new | mintage | count | cheap
    top: int = 5
    qty: str = "1"                  # 1 | max
    budget: int = 0                 # тенге, 0 = без ограничения
    branch_mode: str = "one"        # one | best | many | fixed | any
    branch: str = ""
    hours: str = "shop"             # shop (пока магазин открыт) | own (с at до until)
    at: str = "10:00"
    until: str = "13:00"
    keep_on: bool = True            # после оплаты искать дальше
    interval_ms: int = 1200
    after_first_minutes: int = 5
    preflight_sec: int = 180
    skip_preflight: bool = False
    no_wait: bool = False
    profile: str = ""               # пусто = ~/kazcoins-profile
    channel: str = "chrome"         # chrome | msedge

    def words(self) -> list[str]:
        return [w.strip() for w in self.watch.split(",") if w.strip()]

    def profile_path(self) -> str:
        return os.path.expanduser(self.profile.strip() or default_profile())

    def errors(self) -> dict[str, str]:
        """{поле: что не так}. Пусто, если можно запускать."""
        out = {}
        if self.mode == "name" and not self.words():
            out["watch"] = "Напишите слово из названия монеты"
        if self.mode == "id" and not _within(self.watch_id, 1, 10**7):
            out["watch_id"] = "Укажите номер монеты"
        if self.branch_mode == "fixed" and not (self.branch or "").strip():
            out["branch"] = "Выберите или впишите филиал"
        if self.hours == "own":
            for name, example in (("at", "10:00"), ("until", "13:00")):
                try:
                    parse_at(getattr(self, name) or "")
                except ValueError:
                    out[name] = f"Время в виде {example}"
            if not {"at", "until"} & set(out) and minutes_between(self.at, self.until) <= 0:
                out["until"] = "Позже начала"
        if self.mode == "mintage" and not _within(self.max_mintage, 1, 10**7):
            out["max_mintage"] = "Укажите тираж"
        if not _within(self.budget, 0, 10**9):
            out["budget"] = "Укажите сумму или оставьте пустым"
        for name, lo, hi in (("max_age_days", 0, 20000), ("top", 1, 50), ("interval_ms", 1000, 60000),
                             ("after_first_minutes", 1, 14),
                             ("preflight_sec", 0, 1800)):
            if not _within(getattr(self, name), lo, hi):
                out[name] = f"От {lo} до {hi}"
        return out

    def to_filter(self) -> Filter:
        return Filter(rare_only=self.mode == "rare", max_age_days=self.max_age_days,
                      watch=tuple(self.words()) if self.mode == "name" else (),
                      watch_id=self.watch_id if self.mode == "id" else None,
                      include_app_only=self.include_app_only,
                      max_circulation=self.max_mintage if self.mode == "mintage" else 0)

    def to_args(self) -> list[str]:
        a = [f"--max-age-days={self.max_age_days}", f"--top={self.top}", f"--qty={self.qty}",
             f"--interval-ms={self.interval_ms}", f"--after-first-minutes={self.after_first_minutes}",
             f"--preflight-sec={self.preflight_sec}",
             f"--order={self.order}", f"--budget={self.budget}",
             f"--branch-mode={'one' if self.branch_mode == 'fixed' else self.branch_mode}"]
        own = self.hours == "own"
        a += [f"--at={self.at.strip()}", f"--until={self.until.strip()}"] if own else ["--shop-hours"]
        if self.mode != "rare":
            a.append("--no-rare-only")
        if self.mode == "mintage":
            a.append(f"--max-circulation={self.max_mintage}")
        if self.mode == "name":
            a += [f"--watch={w}" for w in self.words()]
        if self.mode == "id":
            a.append(f"--watch-id={self.watch_id}")
        if self.branch_mode == "fixed":
            a.append(f"--branch={self.branch.strip()}")
        for on, flag in ((self.include_app_only, "--include-app-only"),
                         (self.skip_preflight, "--skip-preflight"), (self.no_wait and own, "--no-wait"),
                         (self.keep_on, "--keep-on")):
            if on:
                a.append(flag)
        return a


def _within(value, lo: int, hi: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi


def from_dict(d) -> Settings:
    """Незнакомые поля и значения не того типа пропускает: остаётся значение по умолчанию."""
    base = Settings()
    if not isinstance(d, dict):
        return base
    good = {}
    for f in fields(Settings):
        if f.name in d:
            v, default = d[f.name], getattr(base, f.name)
            if f.name == "watch_id":
                ok = v is None or type(v) is int
            else:
                ok = type(v) is type(default)
            if ok:
                good[f.name] = v
    for name, allowed in (("mode", ("rare", "mintage", "name", "id", "any")), ("qty", ("1", "max")),
                          ("order", ORDERS), ("branch_mode", ("one", "best", "many", "fixed", "any")),
                          ("hours", ("shop", "own")), ("channel", ("chrome", "msedge"))):
        if good.get(name, getattr(base, name)) not in allowed:
            good.pop(name)
    return replace(base, **good)


BUILTIN = {
    "Максимум монет": Settings(mode="any", order="count", top=50, qty="max", branch_mode="many",
                               after_first_minutes=7),
    "Максимум одним заказом": Settings(mode="any", order="count", top=50, qty="max", branch_mode="best",
                                       after_first_minutes=7),
    "Редкие по тиражу": Settings(mode="mintage", order="mintage", top=50, qty="max", branch_mode="best"),
    "Новый выпуск": Settings(max_age_days=0, top=50, qty="max", branch_mode="best"),
    "По одной каждой": Settings(mode="any", top=50, branch_mode="best", after_first_minutes=7),
    "На сумму": Settings(mode="any", order="cheap", top=50, qty="max", budget=500_000, branch_mode="best"),
    "5 свежих": Settings(),
    "До лимита": Settings(qty="max"),
    "По названию": Settings(mode="name", watch="FIFA"),
}
ABOUT = {
    "Максимум монет": "Как можно больше штук. Сначала филиал, где их больше всего, недостающее из других.",
    "Максимум одним заказом": "Как можно больше штук, но только из одного филиала.",
    "Редкие по тиражу": "Тираж до 1000, начиная с самого малого. До лимита, из одного филиала.",
    "Новый выпуск": "Только вышедшие сегодня. До лимита, из одного филиала.",
    "По одной каждой": "Все разные монеты по одной. Филиал, где их больше.",
    "На сумму": "Как можно больше штук на вашу сумму, начиная с дешёвых. Из одного филиала.",
    "5 свежих": "Пять самых новых монет, по одной. Первый доступный филиал.",
    "До лимита": "Пять самых новых монет, каждой до лимита. Первый доступный филиал.",
    "По названию": "Впишите слово из названия. Все монеты с ним, по одной.",
}
# Встроенный пресет меняет только покупку. Время, Chrome и проверки остаются вашими.
PURCHASE = ("mode", "max_age_days", "max_mintage", "watch", "watch_id", "include_app_only", "order",
            "top", "qty", "budget", "branch_mode", "branch", "after_first_minutes")


class Store:
    def __init__(self, folder: Path):
        self.path = folder / "settings.json"

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def load(self) -> Settings:
        return from_dict(self._read().get("last"))

    def save(self, s: Settings):
        self._write({**self._read(), "last": asdict(s)})

    def _own(self) -> dict:
        own = self._read().get("presets")
        return own if isinstance(own, dict) else {}

    def presets(self) -> dict[str, Settings]:
        return {**{n: from_dict(d) for n, d in self._own().items()},
                **{n: replace(s) for n, s in BUILTIN.items()}}

    def names(self) -> list[str]:
        return list(BUILTIN) + sorted(n for n in self._own() if n not in BUILTIN)

    def fields_of(self, name: str) -> dict:
        """{настройка: значение}, которые меняет этот пресет. Пусто, если такого нет."""
        d = asdict(self.presets()[name]) if name in self.names() else {}
        return {k: v for k, v in d.items() if name not in BUILTIN or k in PURCHASE}

    def save_preset(self, name: str, s: Settings):
        name = name.strip()
        if not name:
            raise ValueError("Напишите название")
        if name in BUILTIN:
            raise ValueError("Это встроенный пресет, выберите другое название")
        self._write({**self._read(), "presets": {**self._own(), name: asdict(s)}})

    def delete_preset(self, name: str):
        if name in BUILTIN:
            raise ValueError("Встроенный пресет удалить нельзя")
        self._write({**self._read(), "presets": {n: d for n, d in self._own().items() if n != name}})
