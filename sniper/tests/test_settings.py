import json
import shlex

import pytest

import sniper
from panel.settings import BUILTIN, Settings, Store


def parsed(**kw):
    return sniper.parse_args(Settings(**kw).to_args())


@pytest.mark.parametrize("kw, expect", [
    ({}, dict(rare_only=True, max_age_days=4000, top=5, qty="1", at="10:00", interval_ms=1200,
              max_minutes=180, after_first_minutes=5, preflight_sec=180, branch=None,
              branch_mode="one", watch=[], watch_id=None, no_wait=False, skip_preflight=False)),
    (dict(mode="name", watch="FIFA, World Cup ,-x"), dict(rare_only=False, watch=["FIFA", "World Cup", "-x"])),
    (dict(mode="id", watch_id=742), dict(rare_only=False, watch_id=742)),
    (dict(mode="any"), dict(rare_only=False, watch=[], watch_id=None)),
    (dict(max_age_days=0, include_app_only=True), dict(max_age_days=0, include_app_only=True)),
    (dict(top=2, qty="max"), dict(top=2, qty="max")),
    (dict(branch_mode="fixed", branch=" Astana "), dict(branch="Astana", branch_mode="one")),
    (dict(branch_mode="any", branch="Astana"), dict(branch=None, branch_mode="any")),
    (dict(at="09:30", interval_ms=2000, max_minutes=60, after_first_minutes=3, preflight_sec=0,
          skip_preflight=True, no_wait=True),
     dict(at="09:30", interval_ms=2000, max_minutes=60, after_first_minutes=3, preflight_sec=0,
          skip_preflight=True, no_wait=True)),
])
def test_settings_become_flags(kw, expect):
    got = vars(parsed(**kw))
    assert {k: got[k] for k in expect} == expect


@pytest.mark.parametrize("kw, field", [
    (dict(at="25:00"), "at"), (dict(at=""), "at"), (dict(at=None), "at"),
    (dict(mode="name", watch=" , "), "watch"), (dict(mode="id"), "watch_id"),
    (dict(interval_ms=200), "interval_ms"), (dict(top=0), "top"), (dict(top=None), "top"),
    (dict(branch_mode="fixed"), "branch"), (dict(after_first_minutes=15), "after_first_minutes"),
])
def test_errors(kw, field):
    assert list(Settings(**kw).errors()) == [field]


def test_defaults_and_builtins_are_valid():
    assert Settings().errors() == {}
    assert all(s.errors() == {} for s in BUILTIN.values())


@pytest.mark.parametrize("text", ["", "{", "[]", '{"last": 5}', '{"last": {"top": "много", "mode": "?"}}'])
def test_broken_file_gives_defaults(tmp_path, text):
    (tmp_path / "settings.json").write_text(text)
    store = Store(tmp_path)
    assert store.load() == Settings()
    store.save(Settings(top=3))
    assert store.load().top == 3


def test_presets(tmp_path):
    store = Store(tmp_path)
    store.save_preset(" Моя ", Settings(top=9))
    store.save(Settings(top=1))
    assert store.names() == ["5 свежих", "До лимита", "По названию", "Моя"]
    assert store.presets()["Моя"].top == 9
    for bad in ("", "5 свежих"):
        with pytest.raises(ValueError):
            store.save_preset(bad, Settings())
    with pytest.raises(ValueError):
        store.delete_preset("5 свежих")
    store.delete_preset("Моя")
    assert "Моя" not in store.names() and store.load().top == 1
    assert json.loads((tmp_path / "settings.json").read_text())


@pytest.mark.parametrize("line", [
    "--rare-only --qty 1 --top 5 --branch-mode one",
    "--qty max --top 5",
    "--watch FIFA Olympic --no-rare-only --top 5",
    "--no-wait --dry-run --max-minutes 2 --top 5 --profile ~/kazcoins-profile",
])
def test_old_command_lines_still_work(line):
    assert sniper.parse_args(shlex.split(line)).top == 5
