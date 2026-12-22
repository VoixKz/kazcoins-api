"""Расчёт покупки: что взять, сколько и в каких филиалах. Без сети и браузера."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

ORDERS = ("new", "mintage", "count", "cheap")
BY_STOCK = ("best", "many")             # режимы, которым нужны остатки по филиалам
PLENTY = 10 ** 6                        # монета в филиале есть, а сколько, сайт не говорит


@dataclass(frozen=True)
class Step:
    """Одна монета: сколько рассчитываем взять и в каких филиалах, по очереди."""
    coin: dict
    count: int
    places: tuple[str, ...] = ()


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)
    branches: list[str] = field(default_factory=list)   # главный первым; пусто, если не считали
    left: dict[int, str] = field(default_factory=dict)  # номер монеты -> почему не берём
    over_budget: bool = False                           # что-то не взяли только из-за суммы

    @property
    def pieces(self) -> int:
        return sum(s.count for s in self.steps)

    @property
    def cost(self) -> int:
        return sum(s.count * (number(s.coin.get("price")) or 0) for s in self.steps)


def number(value) -> int | None:
    """Положительное целое или None."""
    return value if type(value) is int and value > 0 else None


# ------------------------------------------------------------ названия филиалов

def _norm(name: str) -> str:
    words = re.sub(r"\W+", " ", name.casefold()).split()
    return " ".join(w for w in words if w not in ("branch", "филиал", "филиалы"))


CITIES = {"aktau": "Актау", "aktobe": "Актобе", "almaty": "Алматы", "astana": "Астана", "atyrau": "Атырау",
          "karaganda": "Караганда", "kokshetau": "Кокшетау", "kostanay": "Костанай", "kyzylorda": "Кызылорда",
          "pavlodar": "Павлодар", "petropavlovsk": "Петропавловск", "semey": "Семей", "shymkent": "Шымкент",
          "taldykorgan": "Талдыкорган", "taraz": "Тараз", "turkistan": "Туркестан", "uralsk": "Уральск",
          "ust-kamenogorsk": "Усть-Каменогорск", "zhezkazgan": "Жезказган"}


def city(name: str) -> str:
    """'Akmola branch (Kokshetau)' -> 'Кокшетау'. Незнакомый филиал остаётся как на сайте."""
    inside = re.search(r"\(([^)]+)\)", name)
    return CITIES.get((inside.group(1) if inside else _norm(name)).strip().casefold(), name)


def find_branch(name: str, names: list[str]) -> str | None:
    """Тот же филиал среди names. Каталог и страница могут называть его чуть по-разному."""
    want = _norm(name)
    exact = [n for n in names if _norm(n) == want]
    if exact:
        return exact[0]
    near = [n for n in names if want and _norm(n) and (want in _norm(n) or _norm(n) in want)]
    return near[0] if len(near) == 1 else None


# ------------------------------------------------------------ расчёт

def arrange(coins: list[dict], order: str, have=lambda c: 1) -> list[dict]:
    """Кого брать первым. При равенстве вперёд идут новые."""
    far = 10 ** 12
    key = {"new": lambda c: 0,
           "mintage": lambda c: number(c.get("circulation")) or far,
           "cheap": lambda c: number(c.get("price")) or far,
           "count": lambda c: -have(c)}[order]
    return sorted(sorted(coins, key=lambda c: str(c.get("prod_date") or ""), reverse=True), key=key)


def usual_limit(coin: dict) -> int:
    """Обычный лимит на человека (п. 6.14 правил магазина). Точный виден только после входа."""
    def text(key):
        value = coin.get(key)
        return str(value.get("name") if isinstance(value, dict) else value or "").lower()
    metal = text("material_type") + " " + text("metal")
    if re.search(r"gold|silver|\b(au|ag)\b", metal):
        return 2
    if "proof-like" in text("quality") or "proof-like" in text("name"):
        return 5
    return 10 if metal.strip() else 1


def wanted(coin: dict, want_max: bool, limits: dict[int, int], asks: dict[int, int] | None = None) -> int:
    """Сколько штук хотим, если филиал не важен. asks: сколько просили этой монеты, 0 = до лимита."""
    limit = limits.get(coin["id"])
    ask = (asks or {}).get(coin["id"])
    if ask:
        # Обычный лимит здесь не указ: просили больше, значит, пусть решает сайт.
        have = number(coin.get("quantity")) or 1
        n = ask if limit is None else min(ask, limit)
        return min(n, have) if have > 1 else n
    if ask is None and not want_max:
        return 1 if limit is None else min(limit, 1)
    if limit is None:
        limit = usual_limit(coin)
    have = number(coin.get("quantity")) or 1
    return min(limit, have) if have > 1 else limit      # 1 у сайта значит просто «есть»


def _fit(coins, order, top, budget, have):
    """Набирает монеты по порядку, пока хватает мест и денег: ([(монета, штук)], {номер: причина})."""
    out, why, left = [], {}, budget
    for c in arrange(coins, order, have):
        n = have(c)
        if n <= 0:
            continue
        if len(out) >= top:
            why[c["id"]] = f"хватит {top}, эта уже лишняя"
            continue
        if budget:
            price = number(c.get("price"))
            n = min(n, left // price) if price else 0
            if n <= 0:
                why[c["id"]] = "не влезает в сумму" if price else "цена неизвестна"
                continue
            left -= n * price
        out.append((c, n))
    return out, why


def _rank(picked, stock, used: list[str]) -> list[str]:
    """Филиалы по очереди: сначала где уже берём, дальше где больше всего недостающих штук."""
    lack = {c["id"]: n for c, n in picked}
    pool = sorted({b for i in lack for b in stock.get(i, {})})
    out: list[str] = []
    while True:
        gain = {b: sum(min(n, stock.get(i, {}).get(b, 0)) for i, n in lack.items())
                for b in pool if b not in out}
        gain = {b: g for b, g in gain.items() if g > 0}
        if not gain:
            return out
        choice = [b for b in gain if b in used] or list(gain)
        best = max(choice, key=lambda b: gain[b])
        out.append(best)
        for i in lack:
            lack[i] -= min(lack[i], stock.get(i, {}).get(best, 0))


def _last_place(step: Step, stock) -> int:
    """В котором по счёту филиале наберётся нужное число штук."""
    got = 0
    for i, b in enumerate(step.places):
        got += stock[step.coin["id"]][b]
        if got >= step.count:
            return i
    return len(step.places)


def make(coins: list[dict], order: str, top: int, want_max: bool, mode: str, budget: int = 0,
         limits: dict[int, int] | None = None, stock: dict[int, dict[str, int]] | None = None,
         used: list[str] | None = None, asks: dict[int, int] | None = None) -> Plan:
    """
    coins уже подходят под настройки. limits: лимит на человека, вместо неизвестного обычный.
    stock: {номер: {филиал: штук}}. Если там только 0 и 1, это «нет» и «есть», а не штуки.
    used: филиалы, из которых монеты уже в корзине. asks: сколько штук просили, {номер: штук}.

    best: один филиал, где наберётся больше всего штук.
    many: общее число штук наибольшее; главный филиал тот, где их больше всего,
          недостающее добирается из других, и таких филиалов как можно меньше.
    """
    limits, used = limits or {}, used or []
    stock = {i: b for i, b in (stock or {}).items() if b}
    if all(n <= 1 for b in stock.values() for n in b.values()):
        stock = {i: {name: n and PLENTY for name, n in b.items()} for i, b in stock.items()}
    known = [c for c in coins if c["id"] in stock] if mode in BY_STOCK else []
    unknown = [c for c in coins if c["id"] not in stock] if known else list(coins)

    def want(c):
        return wanted(c, want_max, limits, asks)

    plan = Plan(left={c["id"]: "лимит на человека исчерпан" for c in coins if want(c) <= 0})
    picked: list = []
    why: dict[int, str] = {}
    if known and mode == "best":
        names = sorted({b for c in known for b in stock[c["id"]]})
        if used:
            names = [n for n in names if n == find_branch(used[0], names)] or [used[0]]
        best = None
        for b in names:
            got, no = _fit(known, order, top, budget, lambda c: min(want(c), stock[c["id"]].get(b, 0)))
            cost = sum(n * (number(c.get("price")) or 0) for c, n in got)
            score = (sum(n for _, n in got), len(got), -cost)
            if best is None or score > best[0]:
                best = (score, b, got, no)
        _, main, picked, why = best
        plan.branches = [main]
        plan.steps = [Step(c, n, (main,)) for c, n in picked]
        for c in known:
            if want(c) > 0 and not stock[c["id"]].get(main):
                why[c["id"]] = f"нет в филиале «{city(main)}»"
    elif known:
        picked, why = _fit(known, order, top, budget,
                           lambda c: min(want(c), sum(stock[c["id"]].values())))
        names = sorted({b for c in known for b in stock[c["id"]]})
        plan.branches = _rank(picked, stock, [b for b in (find_branch(u, names) for u in used) if b])
        plan.steps = [Step(c, n, tuple(b for b in plan.branches if stock[c["id"]].get(b)))
                      for c, n in picked]
        plan.steps.sort(key=lambda s: _last_place(s, stock))    # сначала весь заказ главного филиала
        for c in known:
            if want(c) > 0 and not sum(stock[c["id"]].values()):
                why[c["id"]] = "нет ни в одном филиале"

    # Монеты, про филиалы которых сайт не ответил: их проверит сама страница монеты.
    spent = plan.cost
    more, no = [], {}
    if len(picked) < top and (not budget or budget > spent):
        more, no = _fit(unknown, order, top - len(picked), budget and budget - spent, want)
    elif unknown:
        no = {c["id"]: "не влезает в сумму" if budget and budget <= spent else
              f"хватит {top}, эта уже лишняя" for c in unknown}
    plan.steps += [Step(c, n, tuple(plan.branches)) for c, n in more]
    plan.left |= why | no
    plan.over_budget = "не влезает в сумму" in plan.left.values()
    return plan
