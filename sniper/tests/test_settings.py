import json
import shlex

import pytest

import sniper
from panel.settings import ABOUT, BUILTIN, Settings, Store


def parsed(**kw):
    return sniper.parse_args(Settings(**kw).to_args())


@pytest.mark.parametrize("kw, expect", [
    ({}, dict(rare_only=True, max_age_days=4000, top=5, qty="1", interval_ms=1200,
              shop_hours=True, keep_on=True, after_first_minutes=0, preflight_sec=180, branch=None,
              branch_mode="one", order="new", budget=0, max_circulation=0, watch=[], watch_id=None, no_wait=False, skip_preflight=False)),
    (dict(mode="name", watch="FIFA, World Cup ,-x"), dict(rare_only=False, watch=["FIFA", "World Cup", "-x"])),
    (dict(mode="id", watch_id=742), dict(rare_only=False, watch_id=742)),
    (dict(mode="any"), dict(rare_only=False, watch=[], watch_id=None)),
    (dict(max_age_days=0, include_app_only=True), dict(max_age_days=0, include_app_only=True)),
    (dict(top=2, qty="max"), dict(top=2, qty="max")),
    (dict(mode="mintage", max_mintage=700, order="mintage"),
     dict(rare_only=False, max_circulation=700, order="mintage")),
    (dict(max_mintage=700), dict(rare_only=True, max_circulation=0)),
    (dict(branch_mode="many", order="count"), dict(branch_mode="many", order="count")),
    (dict(branch_mode="best", order="cheap", budget=500000), dict(branch_mode="best", budget=500000)),
    (dict(branch_mode="fixed", branch=" Astana "), dict(branch="Astana", branch_mode="one")),
    (dict(branch_mode="best", branch="Astana"), dict(branch=None, branch_mode="best")),
    (dict(timer=15, keep_on=False, interval_ms=2000, after_first_minutes=3, preflight_sec=0, skip_preflight=True),
     dict(shop_hours=True, timer=15, keep_on=False, interval_ms=2000, after_first_minutes=3, preflight_sec=0,
          skip_preflight=True)),
    (dict(mode="pick", picks={"742": 1, "75": 10}, qty="1", top=5),
     dict(rare_only=False, pick={742: 1, 75: 10}, top=2)),
    (dict(mode="any", picks={"742": 1}), dict(pick={}, top=5)),
])
def test_settings_become_flags(kw, expect):
    got = vars(parsed(**kw))
    assert {k: got[k] for k in expect} == expect


@pytest.mark.parametrize("kw, field", [
    (dict(timer=-1), "timer"), (dict(timer=1441), "timer"), (dict(mode="pick"), "picks"),
    (dict(mode="name", watch=" , "), "watch"), (dict(mode="id"), "watch_id"),
    (dict(interval_ms=200), "interval_ms"), (dict(top=0), "top"), (dict(top=None), "top"),
    (dict(mode="mintage", max_mintage=None), "max_mintage"), (dict(budget=-5), "budget"),
    (dict(branch_mode="fixed"), "branch"), (dict(after_first_minutes=15), "after_first_minutes"),
])
def test_errors(kw, field):
    assert list(Settings(**kw).errors()) == [field]


def test_builtin_preset_keeps_time_and_chrome(tmp_path):
    store = Store(tmp_path)
    store.save_preset("Моя", Settings(timer=15, mode="pick", picks={"742": 2}))
    assert not {"timer", "keep_on", "profile", "channel", "picks"} & set(store.fields_of("Максимум монет"))
    assert store.fields_of("Моя")["timer"] == 15 and store.fields_of("Моя")["picks"] == {"742": 2}
    assert store.fields_of("нет такого") == {}


def test_defaults_and_builtins_are_valid():
    assert set(ABOUT) == set(BUILTIN)
    assert Settings().errors() == {}
    assert all(s.errors() == {} for s in BUILTIN.values())


@pytest.mark.parametrize("text", ["", "{", "[]", '{"last": 5}', '{"last": {"top": "много", "mode": "?"}}'])
def test_broken_file_gives_defaults(tmp_path, text):
    (tmp_path / "settings.json").write_text(text, encoding="utf-8")
    store = Store(tmp_path)
    assert store.load() == Settings()
    store.save(Settings(top=3))
    assert store.load().top == 3


def test_settings_of_older_versions(tmp_path):
    last = {"hours": "own", "at": "10:00", "no_wait": True, "branch_mode": "any", "top": 3, "branch": "Akmola region",
            "picks": {"742": 2, "75": 0, "x": 1, "9": "2", "10": True}}
    (tmp_path / "settings.json").write_text(json.dumps({"last": last}), encoding="utf-8")
    assert Store(tmp_path).load() == Settings(branch_mode="many", top=3, picks={"742": 2})


def test_presets(tmp_path):
    store = Store(tmp_path)
    store.save_preset(" Моя ", Settings(top=9))
    store.save(Settings(top=1))
    assert store.names() == [*BUILTIN, "Моя"]
    assert store.presets()["Моя"].top == 9
    for bad in ("", "5 свежих"):
        with pytest.raises(ValueError):
            store.save_preset(bad, Settings())
    with pytest.raises(ValueError):
        store.delete_preset("5 свежих")
    store.delete_preset("Моя")
    assert "Моя" not in store.names() and store.load().top == 1
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text, pick", [("742:2", {742: 2}), ("742", {742: 0}), ("742:max", {742: 0})])
def test_pick_flag(text, pick):
    assert sniper.parse_args(["--pick", text]).pick == pick


@pytest.mark.parametrize("text", ["", "x", "742:-1", "742:два"])
def test_bad_pick_flag(text):
    with pytest.raises(SystemExit):
        sniper.parse_args(["--pick", text])


@pytest.mark.parametrize("line", [
    "--rare-only --qty 1 --top 5 --branch-mode one",
    "--qty max --top 5",
    "--watch FIFA Olympic --no-rare-only --top 5",
    "--no-wait --dry-run --max-minutes 2 --top 5 --profile ~/kazcoins-profile",
])
def test_old_command_lines_still_work(line):
    assert sniper.parse_args(shlex.split(line)).top == 5


@pytest.mark.parametrize("args, shop, at, minutes", [
    ([], True, "10:00", 180), (["--qty", "max", "--top", "5"], True, "10:00", 180),
    (["--at", "09:30"], False, "09:30", 180), (["--until", "12:00"], False, "10:00", 180),
    (["--max-minutes", "60"], False, "10:00", 60), (["--no-wait"], False, "10:00", 180),
    (["--shop-hours", "--at", "09:30"], True, "09:30", 180),
])
def test_command_line_works_while_the_shop_is_open(args, shop, at, minutes):
    """Без времени: пока магазин открыт. Указали время: по нему."""
    a = sniper.parse_args(args)
    assert (a.shop_hours, a.at, a.max_minutes) == (shop, at, minutes)


def test_old_wait_after_the_first_coin_is_dropped(tmp_path):
    """Пять и семь минут стояли сами, и корзина столько ждала оплаты. Своё число человека остаётся."""
    (tmp_path / "settings.json").write_text(
        '{"last": {"after_first_minutes": 5, "top": 3}, "presets": {"A": {"after_first_minutes": 9}}}', encoding="utf-8")
    store = Store(tmp_path)
    assert (store.load().after_first_minutes, store.load().top) == (0, 3)
    assert store.presets()["A"].after_first_minutes == 9
    store.save(Settings(after_first_minutes=5))
    assert store.load().after_first_minutes == 5
