"""Настройки пульта: значения, проверка, перевод во флаги бота, хранение и пресеты."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from kazbot.osutil import default_profile
from kazbot.schedule import parse_at
from kazbot.selection import Filter


@dataclass
class Settings:
    mode: str = "rare"              # rare | name | id | any
    max_age_days: int = 4000
    watch: str = ""                 # через запятую
    watch_id: int | None = None
    include_app_only: bool = False
    top: int = 5
    qty: str = "1"                  # 1 | max
    branch_mode: str = "one"        # one | fixed | any
    branch: str = ""
    at: str = "10:00"
    interval_ms: int = 1200
    max_minutes: int = 180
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
        try:
            parse_at(self.at or "")
        except ValueError:
            out["at"] = "Время в виде 10:00"
        for name, lo, hi in (("max_age_days", 0, 20000), ("top", 1, 50), ("interval_ms", 1000, 60000),
                             ("max_minutes", 1, 600), ("after_first_minutes", 1, 14),
                             ("preflight_sec", 0, 1800)):
            if not _within(getattr(self, name), lo, hi):
                out[name] = f"От {lo} до {hi}"
        return out

    def to_filter(self) -> Filter:
        return Filter(rare_only=self.mode == "rare", max_age_days=self.max_age_days,
                      watch=tuple(self.words()) if self.mode == "name" else (),
                      watch_id=self.watch_id if self.mode == "id" else None,
                      include_app_only=self.include_app_only)

    def to_args(self) -> list[str]:
        a = [f"--max-age-days={self.max_age_days}", f"--top={self.top}", f"--qty={self.qty}",
             f"--at={self.at.strip()}", f"--interval-ms={self.interval_ms}",
             f"--max-minutes={self.max_minutes}", f"--after-first-minutes={self.after_first_minutes}",
             f"--preflight-sec={self.preflight_sec}",
             f"--branch-mode={'any' if self.branch_mode == 'any' else 'one'}"]
        if self.mode != "rare":
            a.append("--no-rare-only")
        if self.mode == "name":
            a += [f"--watch={w}" for w in self.words()]
        if self.mode == "id":
            a.append(f"--watch-id={self.watch_id}")
        if self.branch_mode == "fixed":
            a.append(f"--branch={self.branch.strip()}")
        for on, flag in ((self.include_app_only, "--include-app-only"),
                         (self.skip_preflight, "--skip-preflight"), (self.no_wait, "--no-wait")):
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
    for name, allowed in (("mode", ("rare", "name", "id", "any")), ("qty", ("1", "max")),
                          ("branch_mode", ("one", "fixed", "any")), ("channel", ("chrome", "msedge"))):
        if good.get(name, getattr(base, name)) not in allowed:
            good.pop(name)
    return replace(base, **good)


BUILTIN = {
    "5 свежих": Settings(),
    "До лимита": Settings(qty="max"),
    "По названию": Settings(mode="name", watch="FIFA"),
}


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
