"""Настройки пульта: значения, проверка, перевод во флаги бота, хранение и пресеты."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from kazbot.osutil import default_profile
from kazbot.plan import ORDERS
from kazbot.selection import Filter


FORMAT = 2                          # вид файла настроек
MOST_PIECES = 50                    # больше штук одной монеты просить нельзя


@dataclass
class Settings:
    mode: str = "rare"              # pick (отмеченные) | rare (по дате) | mintage | name | id | any
    picks: dict = field(default_factory=dict)   # {"номер": штук}, отмеченные в каталоге
    max_age_days: int = 4000
    max_mintage: int = 1000
    watch: str = ""                 # через запятую
    watch_id: int | None = None
    include_app_only: bool = False
    order: str = "new"              # new | mintage | count | cheap
    top: int = 5
    qty: str = "1"                  # 1 | max
    budget: int = 0                 # тенге, 0 = без ограничения
    branch_mode: str = "one"        # one | best | many | fixed
    branch: str = ""
    keep_on: bool = True            # после оплаты искать дальше
    timer: int = 0                  # остановиться через столько минут после запуска, 0 = без таймера
    interval_ms: int = 1200
    after_first_minutes: int = 0    # сколько ещё искать после первой монеты, 0 = сразу к оплате
    preflight_sec: int = 180
    skip_preflight: bool = False
    profile: str = ""               # пусто = ~/kazcoins-profile
    channel: str = "chrome"         # chrome | msedge

    def words(self) -> list[str]:
        return [w.strip() for w in self.watch.split(",") if w.strip()]

    def profile_path(self) -> str:
        return os.path.expanduser(self.profile.strip() or default_profile())

    def errors(self) -> dict[str, str]:
        """{поле: что не так}. Пусто, если можно запускать."""
        out = {}
        if self.mode == "pick" and not self.picks:
            out["picks"] = "Отметьте монеты в каталоге"
        if self.mode == "name" and not self.words():
            out["watch"] = "Напишите слово из названия монеты"
        if self.mode == "id" and not _within(self.watch_id, 1, 10**7):
            out["watch_id"] = "Укажите номер монеты"
        if self.branch_mode == "fixed" and not (self.branch or "").strip():
            out["branch"] = "Выберите филиал"
        if self.mode == "mintage" and not _within(self.max_mintage, 1, 10**7):
            out["max_mintage"] = "Укажите тираж"
        if not _within(self.budget, 0, 10**9):
            out["budget"] = "Укажите сумму или оставьте пустым"
        for name, lo, hi in (("max_age_days", 0, 20000), ("top", 1, 50), ("interval_ms", 1000, 60000),
                             ("after_first_minutes", 0, 14), ("timer", 0, 1440),
                             ("preflight_sec", 0, 1800)):
            if not _within(getattr(self, name), lo, hi) and not (name == "top" and self.mode == "pick"):
                out[name] = f"От {lo} до {hi}"
        return out

    def asks(self) -> dict[int, int]:
        """{номер: штук} для отмеченных монет, в других режимах пусто."""
        return {int(i): n for i, n in self.picks.items()} if self.mode == "pick" else {}

    def most(self) -> int:
        """Сколько разных монет брать."""
        return len(self.picks) if self.mode == "pick" else self.top

    def to_filter(self) -> Filter:
        return Filter(rare_only=self.mode == "rare", max_age_days=self.max_age_days,
                      watch=tuple(self.words()) if self.mode == "name" else (),
                      watch_id=self.watch_id if self.mode == "id" else None,
                      include_app_only=self.include_app_only,
                      max_circulation=self.max_mintage if self.mode == "mintage" else 0,
                      ids=frozenset(self.asks()))

    def to_args(self) -> list[str]:
        a = [f"--max-age-days={self.max_age_days}", f"--top={self.most()}", f"--qty={self.qty}",
             f"--interval-ms={self.interval_ms}", f"--after-first-minutes={self.after_first_minutes}",
             f"--preflight-sec={self.preflight_sec}",
             f"--order={self.order}", f"--budget={self.budget}",
             f"--branch-mode={'one' if self.branch_mode == 'fixed' else self.branch_mode}"]
        a += ["--shop-hours", f"--timer={self.timer}"]
        if self.mode != "rare":
            a.append("--no-rare-only")
        a += [f"--pick={i}:{n}" for i, n in self.asks().items()]
        if self.mode == "mintage":
            a.append(f"--max-circulation={self.max_mintage}")
        if self.mode == "name":
            a += [f"--watch={w}" for w in self.words()]
        if self.mode == "id":
            a.append(f"--watch-id={self.watch_id}")
        if self.branch_mode == "fixed":
            a.append(f"--branch={self.branch.strip()}")
        for on, flag in ((self.include_app_only, "--include-app-only"),
                         (self.skip_preflight, "--skip-preflight"), (self.keep_on, "--keep-on")):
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
    if d.get("branch_mode") == "any":       # «свой филиал каждой монете» из прошлых версий
        d = {**d, "branch_mode": "many"}
    if str(d.get("branch")).lower().endswith("region"):     # там были области, таких филиалов на сайте нет
        d = {**d, "branch": ""}
    good = {}
    for f in fields(Settings):
        if f.name in d:
            v, default = d[f.name], getattr(base, f.name)
            if f.name == "watch_id":
                ok = v is None or type(v) is int
            elif f.name == "picks":
                ok = isinstance(v, dict)
                v = {i: n for i, n in v.items() if str(i).isdigit() and _within(n, 1, MOST_PIECES)} if ok else {}
            else:
                ok = type(v) is type(default)
            if ok:
                good[f.name] = v
    for name, allowed in (("mode", ("pick", "rare", "mintage", "name", "id", "any")), ("qty", ("1", "max")),
                          ("order", ORDERS), ("branch_mode", ("one", "best", "many", "fixed")), ("channel", ("chrome", "msedge"))):
        if good.get(name, getattr(base, name)) not in allowed:
            good.pop(name)
    return replace(base, **good)


BUILTIN = {
    "Максимум монет": Settings(mode="any", order="count", top=50, qty="max", branch_mode="many"),
    "Максимум одним заказом": Settings(mode="any", order="count", top=50, qty="max", branch_mode="best"),
    "Редкие по тиражу": Settings(mode="mintage", order="mintage", top=50, qty="max", branch_mode="best"),
    "Новый выпуск": Settings(max_age_days=0, top=50, qty="max", branch_mode="best"),
    "По одной каждой": Settings(mode="any", top=50, branch_mode="best"),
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
        except (OSError, ValueError):
            return {}
        if not isinstance(d, dict):
            return {}
        if d.get("v") != FORMAT:
            own = d.get("presets")
            for old in [d.get("last"), *(own.values() if isinstance(own, dict) else ())]:
                if isinstance(old, dict) and old.get("after_first_minutes") in (5, 7):
                    old["after_first_minutes"] = 0      # столько стояло само, человек этого не выбирал
        return d

    def _write(self, d: dict):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({**d, "v": FORMAT}, ensure_ascii=False, indent=2), encoding="utf-8")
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
