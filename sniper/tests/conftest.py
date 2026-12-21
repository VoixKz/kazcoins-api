import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
# До импорта kazbot: проверки не трогают настоящий сайт и папку пользователя.
os.environ["KAZCOINS_HOME"] = tempfile.mkdtemp(prefix="kazpult-test-")
os.environ["KAZCOINS_API"] = "http://127.0.0.1:9"
os.environ["KAZCOINS_SITE"] = "http://127.0.0.1:9"
os.environ["KAZCOINS_HEADLESS"] = "1"
os.environ["KAZCOINS_QUIET"] = "1"

import pytest  # noqa: E402


@pytest.fixture
def shop(monkeypatch):
    from fake_shop import FakeShop
    from kazbot import api
    with FakeShop() as s:
        monkeypatch.setattr(api, "API", s.url)
        monkeypatch.setattr(api, "SITE", s.url)
        yield s


@pytest.fixture(scope="session")
def pw():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        yield p
