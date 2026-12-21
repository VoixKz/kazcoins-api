"""Настоящий бот отдельным процессом на учебном магазине."""

import os
import shutil
import subprocess
import sys
import time

import pytest

from kazbot.link import LinkClient
from panel.botproc import SNIPER, BotProc
from panel.settings import Settings


@pytest.fixture
def env(shop, tmp_path, monkeypatch):
    for k, v in (("KAZCOINS_HOME", tmp_path / "home"), ("KAZCOINS_API", shop.url),
                 ("KAZCOINS_SITE", shop.url)):
        monkeypatch.setenv(k, str(v))
    yield Settings(profile=str(tmp_path / "profile"), no_wait=True, skip_preflight=True, top=1)
    c = LinkClient.read()
    if c and c.state():
        os.kill(c.pid, 15)


def wait(bot, check, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        bot.poll()
        if bot.last and check(bot.last):
            return bot.last
        time.sleep(0.1)
    raise AssertionError(f"не дождался, последнее состояние: {bot.last}\n{bot.log[-8:]}")


def bots():
    out = subprocess.run(["pgrep", "-f", f"{SNIPER} --serve"], capture_output=True, text=True).stdout
    return len(out.split())


def test_login_start_reattach_stop(env, shop):
    shop.add_coin(1, quantity=0)
    bot = BotProc()
    bot.login(env)
    assert wait(bot, lambda s: s["stage"] == "login")["busy"] is False
    pid = bot.last["pid"]
    bot.start(env)
    bot.start(env)                                   # двойное нажатие
    wait(bot, lambda s: s["busy"] and s["start_text"])
    second = BotProc()                               # пульт закрыли и открыли снова
    second.start(env)
    assert wait(second, lambda s: s["busy"])["pid"] == pid
    assert any("Войдите" in x["text"] for x in second.log)
    second.stop()
    assert wait(second, lambda s: s["stage"] == "stopped")["message"] == "Остановлено"
    wait(second, lambda s: second._client is None, 10)
    assert LinkClient.find() is None


def test_browser_missing(env):
    env.channel = "msedge"
    if shutil.which("true") and os.path.exists("/Applications/Microsoft Edge.app"):
        pytest.skip("Edge установлен")
    bot = BotProc()
    bot.login(env)
    assert "Не найден Microsoft Edge" in wait(bot, lambda s: s["stage"] == "error")["message"]


def test_killed_bot_is_reported(env):
    bot = BotProc()
    bot.login(env)
    wait(bot, lambda s: s["stage"] == "login")
    os.kill(bot.last["pid"], 9)
    assert "неожиданно" in wait(bot, lambda s: s["stage"] == "error")["message"]


def test_dry_run_without_chrome(env, shop):
    shop.add_coin(1).add_coin(2, quantity=0)
    r = subprocess.run([sys.executable, str(SNIPER), "--dry-run"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0
    assert "добавил бы #1" in r.stdout and "пропустил бы #2" in r.stdout and "нет в наличии" in r.stdout
