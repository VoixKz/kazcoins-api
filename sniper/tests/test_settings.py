import json
import shlex

import pytest

import sniper
from panel.settings import ABOUT, BUILTIN, Settings, Store


def parsed(**kw):
    return sniper.parse_args(Settings(**kw).to_args())


@pytest.mark.parametrize("kw, expect", [
    ({}, dict(rare_only=True, max_age_days=4000, top=5, qty="1", interval_ms=1200,
              shop_hours=True, keep_on=True, after_first_minutes=5, preflight_sec=180, branch=None,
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
    (dict(branch_mode="any", branch="Astana"), dict(branch=None, branch_mode="any")),
    (dict(no_wait=True, at="09:30"), dict(shop_hours=True, no_wait=False, at="10:00", until=None)),
    (dict(hours="own", at="09:30", until="12:15", keep_on=False, interval_ms=2000, after_first_minutes=3, preflight_sec=0,
          skip_preflight=True, no_wait=True),
     dict(shop_hours=False, at="09:30", until="12:15", keep_on=False, interval_ms=2000, after_first_minutes=3, preflight_sec=0,
          skip_preflight=True, no_wait=True)),
])
def test_settings_become_flags(kw, expect):
    got = vars(parsed(**kw))
    assert {k: got[k] for k in expect} == expect


@pytest.mark.parametrize("kw, field", [
    (dict(hours="own", at="25:00"), "at"), (dict(hours="own", at=""), "at"), (dict(hours="own", at=None), "at"),
    (dict(hours="own", until="09:00"), "until"), (dict(hours="own", until="10:00"), "until"),
    (dict(hours="own", until=""), "until"),
    (dict(mode="name", watch=" , "), "watch"), (dict(mode="id"), "watch_id"),
    (dict(interval_ms=200), "interval_ms"), (dict(top=0), "top"), (dict(top=None), "top"),
    (dict(mode="mintage", max_mintage=None), "max_mintage"), (dict(budget=-5), "budget"),
    (dict(branch_mode="fixed"), "branch"), (dict(after_first_minutes=15), "after_first_minutes"),
])
def test_errors(kw, field):
    assert list(Settings(**kw).errors()) == [field]


def test_builtin_preset_keeps_time_and_chrome(tmp_path):
    store = Store(tmp_path)
    store.save_preset("Моя", Settings(at="11:30"))
    assert not {"hours", "at", "until", "keep_on", "profile", "channel", "no_wait"} & set(store.fields_of("Максимум монет"))
    assert store.fields_of("Моя")["at"] == "11:30"
    assert store.fields_of("нет такого") == {}


def test_defaults_and_builtins_are_valid():
    assert set(ABOUT) == set(BUILTIN)
    assert Settings().errors() == {} and Settings(at="").errors() == {}
    assert all(s.errors() == {} for s in BUILTIN.values())


@pytest.mark.parametrize("text", ["", "{", "[]", '{"last": 5}', '{"last": {"top": "много", "mode": "?"}}'])
def test_broken_file_gives_defaults(tmp_path, text):
    (tmp_path / "settings.json").write_text(text, encoding="utf-8")
    store = Store(tmp_path)
    assert store.load() == Settings()
    store.save(Settings(top=3))
    assert store.load().top == 3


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
def test_bat_files_work_while_the_shop_is_open(args, shop, at, minutes):
    """Файлы .bat запускают без времени: значит, пока магазин открыт. Указали время: как раньше."""
    a = sniper.parse_args(args)
    assert (a.shop_hours, a.at, a.max_minutes) == (shop, at, minutes)
