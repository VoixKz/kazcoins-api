"""Какие монеты подходят под настройки. Только вычисления, без сети и браузера."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class Filter:
    rare_only: bool = True
    max_age_days: int = 4000
    watch: tuple[str, ...] = ()
    watch_id: int | None = None
    include_app_only: bool = False
    max_circulation: int = 0            # 0 = тираж не важен
    ids: frozenset[int] = frozenset()   # только эти монеты, пусто = любые


def _prod_date(coin: dict) -> date | None:
    try:
        return datetime.strptime(str(coin.get("prod_date"))[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def reject_reason(coin: dict, flt: Filter, today: date, soon: set[int],
                  need_stock: bool = True) -> str | None:
    """None, если монета подходит. Иначе короткая причина для человека."""
    if flt.ids:
        if coin.get("id") not in flt.ids:
            return "не отмечена"
    elif flt.watch_id is not None:
        if coin.get("id") != flt.watch_id:
            return "другой номер"
    elif flt.watch:
        name = str(coin.get("name") or "").lower()
        if not any(w.lower() in name for w in flt.watch):
            return "другое название"

    if coin.get("is_active") != 1:
        return "не продаётся"
    if coin.get("is_sale_mobile_app_only") == 1 and not flt.include_app_only:
        return "только в мобильном приложении"

    if flt.rare_only and coin.get("id") not in soon:
        prod = _prod_date(coin)
        if prod is None:
            return "нет даты выпуска"
        if (today - prod).days > flt.max_age_days:
            return "выпущена раньше выбранного срока"

    if flt.max_circulation > 0:
        made = coin.get("circulation")
        if not isinstance(made, int) or made <= 0:
            return "тираж не указан"
        if made > flt.max_circulation:
            return "тираж больше выбранного"

    if need_stock and (coin.get("quantity") or 0) <= 0:
        return "нет в наличии"
    return None


def pick(coins: list[dict], flt: Filter, today: date, soon: set[int],
         limit: int | None = None, exclude=frozenset(), need_stock: bool = True) -> list[dict]:
    """Подходящие монеты от новых к старым, не больше limit. None = все."""
    good = [c for c in coins
            if isinstance(c.get("id"), int) and c["id"] not in exclude
            and reject_reason(c, flt, today, soon, need_stock) is None]
    good.sort(key=lambda c: str(c.get("prod_date") or ""), reverse=True)
    return good if limit is None else good[:max(0, limit)]
