"""Расчёт покупки: монеты, филиалы, сумма."""

import itertools
import random

import pytest

from kazbot import api
from kazbot.plan import arrange, city, find_branch, make, usual_limit


def coin(id, price=1000, quantity=99, **kw):
    return {"id": id, "name": f"COIN {id}", "prod_date": "2026-01-01", "price": price,
            "quantity": quantity, "circulation": 1000, **kw}


def got(plan):
    return {s.coin["id"]: s.count for s in plan.steps}


def test_order():
    a = coin(1, 500, prod_date="2024-01-01", circulation=300)
    b = coin(2, 900, prod_date="2026-01-01", circulation=5000)
    c = coin(3, 100, prod_date="2025-01-01", circulation=None)
    have = {1: 2, 2: 5, 3: 10}
    order = lambda how: [x["id"] for x in arrange([a, b, c], how, lambda x: have[x["id"]])]
    assert order("new") == [2, 3, 1]
    assert order("mintage") == [1, 2, 3]            # без тиража в самом конце
    assert order("cheap") == [3, 1, 2]
    assert order("count") == [3, 2, 1]


def test_best_takes_the_branch_with_most_pieces():
    coins = [coin(1), coin(2)]
    stock = {1: {"Astana": 1, "Almaty": 5}, 2: {"Astana": 3, "Almaty": 1}}
    p = make(coins, "new", 50, True, "best", limits={1: 5, 2: 5}, stock=stock)
    assert p.branches == ["Almaty"] and p.pieces == 6
    assert all(s.places == ("Almaty",) for s in p.steps)


def test_one_of_each_takes_the_branch_with_most_kinds():
    coins = [coin(1), coin(2), coin(3)]
    stock = {1: {"Astana": 90}, 2: {"Almaty": 1}, 3: {"Almaty": 1}}
    p = make(coins, "new", 50, False, "best", stock=stock)
    assert p.branches == ["Almaty"] and got(p) == {2: 1, 3: 1}
    assert p.left == {1: "нет в филиале «Алматы»"}


def test_many_tops_up_from_other_branches():
    coins = [coin(1), coin(2)]
    stock = {1: {"Astana": 3, "Almaty": 2, "Oral": 1}, 2: {"Astana": 4, "Oral": 9}}
    p = make(coins, "count", 50, True, "many", limits={1: 5, 2: 4}, stock=stock)
    assert got(p) == {1: 5, 2: 4}
    assert p.branches == ["Astana", "Almaty"]       # Oral не нужен
    assert [s.coin["id"] for s in p.steps] == [2, 1]     # сначала то, что целиком в главном


def test_many_stays_in_one_branch_when_it_is_enough():
    p = make([coin(1)], "count", 50, True, "many", limits={1: 5}, stock={1: {"Astana": 5, "Almaty": 5}})
    assert p.pieces == 5 and len(p.branches) == 1


def test_used_branch_goes_first():
    coins, limits = [coin(1)], {1: 2}
    stock = {1: {"Astana": 9, "Almaty": 9}}
    for mode in ("best", "many"):
        p = make(coins, "new", 5, True, mode, limits=limits, stock=stock, used=["Almaty branch"])
        assert p.branches == ["Almaty"], mode
    stock = {1: {"Astana": 9, "Almaty": 1}}
    p = make(coins, "new", 5, True, "many", limits=limits, stock=stock, used=["Almaty branch"])
    assert p.branches == ["Almaty", "Astana"]
    p = make(coins, "new", 5, True, "best", limits=limits, stock=stock, used=["Oral"])
    assert p.steps == [] and p.left == {1: "нет в филиале «Oral»"}


def test_budget():
    coins = [coin(1, 300), coin(2, 1000), coin(3, None)]
    p = make(coins, "cheap", 50, True, "one", budget=2000, limits={1: 3, 2: 5, 3: 5})
    assert got(p) == {1: 3, 2: 1} and p.cost == 1900 and not p.over_budget
    assert p.left == {3: "цена неизвестна"}
    p = make(coins, "cheap", 50, True, "one", budget=200, limits={1: 3})
    assert p.steps == [] and p.over_budget


def test_top_and_limits():
    p = make([coin(1), coin(2), coin(3)], "new", 1, True, "one", limits={1: 0, 2: 4})
    assert got(p) == {2: 4}
    assert p.left == {1: "лимит на человека исчерпан", 3: "хватит 1, эта уже лишняя"}


def test_unknown_stock_is_left_to_the_coin_page():
    p = make([coin(1), coin(2)], "new", 5, True, "best", limits={1: 2, 2: 2}, stock={1: {"Astana": 2}})
    assert got(p) == {1: 2, 2: 2} and p.steps[1].places == ("Astana",)
    p = make([coin(1)], "new", 5, True, "many", limits={1: 2}, stock={})
    assert got(p) == {1: 2} and p.branches == [] and p.steps[0].places == ()


def test_site_that_only_says_yes_or_no():
    """Сайт вместо остатков отдаёт 1 и 0. Единица значит «есть», а не одну штуку."""
    coins = [coin(1, quantity=1), coin(2, quantity=1), coin(3, quantity=1)]
    stock = {1: {"Astana": 1, "Almaty": 1}, 2: {"Astana": 0, "Almaty": 1}, 3: {"Astana": 1, "Almaty": 0}}
    limits = {1: 5, 2: 10, 3: 2}
    p = make(coins, "count", 50, True, "best", limits=limits, stock=stock)
    assert p.branches == ["Almaty"] and got(p) == {1: 5, 2: 10}
    p = make(coins, "count", 50, True, "many", limits=limits, stock=stock)
    assert p.branches == ["Almaty", "Astana"] and got(p) == {1: 5, 2: 10, 3: 2}
    assert [s.coin["id"] for s in p.steps] == [2, 1, 3]
    assert got(make(coins, "count", 50, False, "many", stock=stock)) == {1: 1, 2: 1, 3: 1}


@pytest.mark.parametrize("kw, n", [
    (dict(material_type={"name": "Silver"}, metal={"name": "Ag 925"}), 2),
    (dict(material_type={"name": "Gold"}), 2), (dict(material_type=None, metal={"name": "Au 999"}), 2),
    (dict(material_type={"name": "Base metals"}, quality={"name": "proof-like"}), 5),
    (dict(material_type={"name": "Base metals"}, name="ARYSTAN (proof-like)"), 5),
    (dict(material_type={"name": "Base metals"}, quality={"name": "brilliant uncirculated"}), 10),
    (dict(material_type=None, metal=None), 1), ({}, 1),
])
def test_usual_limit(kw, n):
    assert usual_limit(coin(1, **kw)) == n


def test_random_plans_against_brute_force():
    """best и many сверяются с полным перебором на 400 случайных магазинах."""
    rnd = random.Random(7)
    names = ["A", "B", "C", "D"]
    for _ in range(400):
        coins = [coin(i) for i in range(1, rnd.randint(2, 6))]
        limits = {c["id"]: rnd.choice([1, 2, 5, 10]) for c in coins}
        stock = {c["id"]: {b: rnd.choice([0, 0, 1, 3, 8]) for b in names} for c in coins}
        if max(n for b in stock.values() for n in b.values()) <= 1:
            continue                                # это не остатки, а «есть» и «нет»

        def total(branches):
            return sum(min(limits[i], sum(stock[i][b] for b in branches)) for i in limits)
        best = make(coins, "count", 50, True, "best", limits=limits, stock=stock)
        many = make(coins, "count", 50, True, "many", limits=limits, stock=stock)
        assert best.pieces == max(total([b]) for b in names)
        assert many.pieces == total(names)
        assert total(many.branches) == many.pieces
        if many.pieces:
            assert total(many.branches[:1]) == max(total([b]) for b in names)
            fewest = min(n for n in range(1, 5) for x in itertools.combinations(names, n)
                         if total(x) == many.pieces)
            assert len(many.branches) <= fewest + 1


@pytest.mark.parametrize("name, among, same", [
    ("Astana", ["Almaty branch", "Astana branch"], "Astana branch"),
    ("Филиал Астана", ["Астана"], "Астана"),
    ("Almaty", ["Almaty region branch", "Almaty branch"], "Almaty branch"),
    ("Almaty", ["Almaty 1", "Almaty 2"], None),
    ("Astana", ["Oral"], None), ("", ["Oral"], None),
])
def test_same_branch_under_another_name(name, among, same):
    assert find_branch(name, among) == same


@pytest.mark.parametrize("data, expect", [
    ([{"branch": {"id": 1, "name": "Astana"}, "quantity": 5}], {"Astana": 5}),
    ([{"branch_id": 1, "branch_name": "Astana", "count": "5"}], {"Astana": 5}),
    ([{"id": 1, "name": "Astana", "quantity": 5}, {"id": 2, "name": "Oral", "quantity": 0}],
     {"Astana": 5, "Oral": 0}),
    ({"branches": [{"name": "Astana", "quantity": 5}]}, {"Astana": 5}),
    ({"Astana": 5}, {"Astana": 5}),
    ({"quantity": 5}, None), ({"id": 5}, None), (5, None), (None, None), ([], None),
    ([{"name": "Astana"}], None), ([{"quantity": 5}], None), (["Astana"], None),
])
def test_stock_answer(data, expect):
    assert api.read_branches(data) == expect


@pytest.mark.parametrize("name, ru", [
    ("Akmola branch (Kokshetau)", "Кокшетау"), ("Central branch (Astana)", "Астана"), ("Pavlodar branch", "Павлодар"),
    ("Branch in Zhetysu region (Taldykorgan)", "Талдыкорган"), ("New branch", "New branch"), ("", ""),
])
def test_city(name, ru):
    assert city(name) == ru


def test_exactly_what_was_asked():
    silver = dict(material_type={"name": "Silver"})
    coins = [coin(1, quantity=1, **silver), coin(2, quantity=1, **silver), coin(3, quantity=1), coin(4, quantity=2)]
    asks = {1: 1, 2: 0, 3: 7, 4: 5}
    plan = make(coins, "new", 4, False, "one", asks=asks)
    assert got(plan) == {1: 1, 2: 2, 3: 7, 4: 2}            # 0 = до лимита, больше остатка не бывает
    assert got(make(coins, "new", 4, False, "one", limits={3: 5, 1: 0}, asks=asks)) == {2: 2, 3: 5, 4: 2}
    assert got(make(coins, "new", 4, True, "best", asks={1: 1, 3: 4},
                    stock={1: {"A": 1, "B": 0}, 3: {"A": 1, "B": 1}, 2: {"A": 0}, 4: {"A": 0}})) == {1: 1, 3: 4}
