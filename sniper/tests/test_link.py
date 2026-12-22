import queue
import stat
import sys
import urllib.error

import pytest

from kazbot import link, osutil
from kazbot.link import BotState, LinkClient, LinkServer


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZCOINS_HOME", str(tmp_path))
    state, commands = BotState(), queue.Queue()
    srv = LinkServer(state, commands)
    yield srv, state, commands
    srv.close()


def test_two_panels_see_the_same(server):
    srv, state, commands = server
    state.update(added=[{"id": 1}])
    state.log("раз")
    a, b = LinkClient.find(), LinkClient.find()
    assert a.state()["added"] == b.state()["added"] == [{"id": 1}]
    state.log("два")
    assert [x["text"] for x in a.state(since=1)["log"]] == ["два"]
    a.send("start", ["--top=1"])
    assert commands.get(timeout=1) == ("start", ["--top=1"])
    assert b.state()["busy"] is True


def test_wrong_key_is_refused(server):
    c = LinkClient.find()
    c.key = "чужой".encode().hex()
    with pytest.raises(urllib.error.HTTPError) as e:
        c._call("/state")
    assert e.value.code == 403
    assert c.send("stop") is False and server[2].empty()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="права файлов Unix")
def test_key_file_is_private(server, tmp_path):
    assert stat.S_IMODE((tmp_path / "bot.json").stat().st_mode) == 0o600


def test_stale_file(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZCOINS_HOME", str(tmp_path))
    assert LinkClient.find() is None
    (tmp_path / "bot.json").write_text('{"port": 9, "key": "x", "pid": 1}', encoding="utf-8")
    assert LinkClient.find() is None
    (tmp_path / "bot.json").write_text("мусор", encoding="utf-8")
    assert LinkClient.find() is None


def test_broken_output_does_not_stop_the_bot(monkeypatch):
    class Closed:
        def write(self, *a):
            raise BrokenPipeError
        flush = write
    monkeypatch.setattr(sys, "stdout", Closed())
    osutil.log("строка")


def test_notification_text_cannot_run_commands():
    win = osutil._win_script("t", "it's $(calc) `n")
    assert "CreateTextNode('it''s $(calc) `n')" in win
    mac = osutil._mac_script("t", 'a" & do shell script "x\\')
    assert mac.count('"') == 6 and "\\" not in mac
    assert link.LOG_KEEP == 500


def test_new_search_remembers_the_login():
    st = BotState()
    st.update(login=True, stage="ready", found=[{"id": 1}])
    st.reset()
    snap = st.snapshot()
    assert snap["login"] is True and snap["found"] == []
