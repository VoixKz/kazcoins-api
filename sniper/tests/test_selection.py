from datetime import date

from kazbot.selection import Filter, pick, reject_reason

TODAY = date(2026, 12, 22)


def coin(id, prod="2026-12-22", **kw):
    return {"id": id, "name": f"COIN {id}", "is_active": 1, "quantity": 5, "prod_date": prod, **kw}


def ids(coins, flt=Filter(), limit=99, soon=frozenset(), **kw):
    return [c["id"] for c in pick(coins, flt, TODAY, set(soon), limit, **kw)]


def test_age_is_strict():
    coins = [coin(1), coin(2, "2026-12-21"), coin(3, "2020-01-01")]
    assert ids(coins, Filter(max_age_days=0)) == [1]
    assert ids(coins, Filter(max_age_days=1)) == [1, 2]
    assert ids(coins, Filter(max_age_days=4000)) == [1, 2, 3]


def test_announced_coin_ignores_age():
    assert ids([coin(3, "2020-01-01")], Filter(max_age_days=0), soon={3}) == [3]


def test_app_only_needs_permission():
    c = coin(1, is_sale_mobile_app_only=1)
    assert ids([c]) == []
    assert reject_reason(c, Filter(), TODAY, set()) == "только в мобильном приложении"
    assert ids([c], Filter(include_app_only=True)) == [1]


def test_order_limit_exclude():
    coins = [coin(1, "2024-01-01"), coin(2, "2026-01-01"), coin(3, "2025-01-01")]
    assert ids(coins) == [2, 3, 1]
    assert ids(coins, limit=2) == [2, 3]
    assert ids(coins, exclude={2}) == [3, 1]
    assert ids(coins, limit=-1) == []


def test_by_name_and_id_ignore_age():
    coins = [coin(1, "1999-01-01", name="FIFA 2026"), coin(2, name="Yurt")]
    assert ids(coins, Filter(rare_only=False, watch=("fifa",))) == [1]
    assert ids(coins, Filter(rare_only=False, watch_id=2)) == [2]


def test_stock():
    coins = [coin(1, quantity=0), coin(2)]
    assert ids(coins) == [2]
    assert ids(coins, need_stock=False) == [1, 2]


def test_empty_fields_do_not_crash():
    broken = {"id": 7, "name": None, "is_active": 1, "quantity": None, "prod_date": None}
    assert ids([broken, {"id": None}, {}, coin(1, "мусор")]) == []
    assert ids([broken], Filter(rare_only=False), need_stock=False) == [7]


def test_only_marked_coins():
    flt = Filter(rare_only=False, ids=frozenset({2, 3}))
    assert ids([coin(1), coin(2, "2001-01-01"), coin(3, quantity=0)], flt) == [2]
    assert reject_reason(coin(1), flt, TODAY, set()) == "не отмечена"
