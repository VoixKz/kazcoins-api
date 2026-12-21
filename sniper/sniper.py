"""
kazcoins sniper: следит за появлением монет и кладёт их в корзину.

  1. Открывает Chrome с отдельным профилем. Вход через ЭЦП делаете вы.
  2. Ждёт 10:00 по Астане, за 3 минуты до старта проверяет сайт и вход.
  3. Опрашивает публичный каталог и находит монеты под ваши настройки.
  4. Кладёт их в корзину по одной и открывает корзину. Оплачиваете вы (около 15 минут).

Капчу v3 проходит сам браузер. Если появится v2, бот попросит поставить галочку.
Графический пульт: pult.py.
"""

from __future__ import annotations

import argparse
import os
import queue
import shutil
import sys

from kazbot import api
from kazbot.hunt import BrowserGone, CannotOpen, Hunt, StopHunt, make_filter
from kazbot.link import BotState, LinkClient, LinkServer
from kazbot.osutil import add_log_sink, default_profile, log, notify, open_log_file, system_profile
from kazbot.schedule import now_almaty, parse_at
from kazbot.selection import pick, reject_reason


def _time(text: str) -> str:
    try:
        parse_at(text)
    except ValueError:
        raise argparse.ArgumentTypeError("нужно время ЧЧ:ММ, например 10:00") from None
    return text


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="kazcoins sniper")
    ap.add_argument("--watch", nargs="*", action="extend", default=[],
                    help="подстроки названий: --watch FIFA Olympic")
    ap.add_argument("--watch-id", type=int, default=None, help="конкретный номер монеты")
    ap.add_argument("--rare-only", action="store_true", default=True,
                    help="только новинки и редкие (по умолчанию ВКЛ). Отключить: --no-rare-only")
    ap.add_argument("--no-rare-only", dest="rare_only", action="store_false",
                    help="брать любую монету с остатком")
    ap.add_argument("--max-age-days", type=int, default=4000,
                    help="брать монеты, выпущенные за последние N дней (по умолчанию 4000 = почти все)")
    ap.add_argument("--include-app-only", action="store_true",
                    help="пробовать и монеты «только для мобильного приложения»")
    ap.add_argument("--top", type=int, default=5, help="сколько разных монет взять (новые к старым)")
    ap.add_argument("--qty", default="1", choices=["1", "max"],
                    help="сколько брать каждой: 1 (по умолчанию) или max (до лимита)")
    ap.add_argument("--at", type=_time, default="10:00", help="старт по Астане, ЧЧ:ММ")
    ap.add_argument("--interval-ms", type=int, default=1200, help="интервал опроса каталога")
    ap.add_argument("--max-minutes", type=int, default=180, help="сколько минут искать после старта")
    ap.add_argument("--after-first-minutes", type=float, default=0,
                    help="сколько минут искать остальные монеты после первой (0 = без ограничения)")
    ap.add_argument("--profile", default=None, help="папка профиля Chrome (по умолчанию ~/kazcoins-profile)")
    ap.add_argument("--copy-profile", action="store_true",
                    help="работать на копии основного профиля Chrome")
    ap.add_argument("--channel", default="chrome", help="chrome / msedge / ''")
    ap.add_argument("--browser-only", action="store_true", help="только открыть браузер для входа")
    ap.add_argument("--dry-run", action="store_true",
                    help="показать, какие монеты подходят, и выйти. Chrome не нужен")
    ap.add_argument("--no-wait", action="store_true", help="не ждать --at, начать сразу")
    ap.add_argument("--preflight-sec", type=int, default=180,
                    help="за сколько секунд до старта проверить сайт и вход")
    ap.add_argument("--skip-preflight", action="store_true", help="не делать проверку перед стартом")
    ap.add_argument("--branch", default=None, help="название филиала (например 'Astana')")
    ap.add_argument("--branch-mode", choices=["one", "any"], default="one",
                    help="one = все монеты из одного филиала, корзину можно оплатить; "
                         "any = каждая из своего, одной корзиной оплатить не выйдет")
    ap.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)   # запуск из пульта
    return ap.parse_args(argv)


def resolve_profile(args) -> str:
    profile = os.path.expanduser(args.profile or default_profile())
    if not args.copy_profile:
        return profile
    src = os.path.expanduser(args.profile or system_profile() or "")
    dst = os.path.join(os.path.expanduser("~"), "kazcoins-chrome-profile")
    if not os.path.isdir(dst):
        log("копирую профиль", src, "->", dst)
        try:
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
                "Cache", "Code Cache", "GPUCache", "ShaderCache", "Service Worker"))
        except Exception as e:
            log(f"не удалось скопировать профиль: {e}")
            log("запустите без --copy-profile: бот создаст отдельный профиль сам")
            sys.exit(3)
    return dst


def dry_run(args) -> int:
    """Одна проверка каталога без Chrome и входа."""
    try:
        coins = api.catalogue()
    except Exception as e:
        log("каталог не ответил:", e)
        return 1
    soon, flt, today = api.soon_on_sale_ids(), make_filter(args), now_almaty().date()
    good = pick(coins, flt, today, soon, args.top)
    for c in good:
        log(f"добавил бы #{c['id']} {c.get('name')}, выпуск {c.get('prod_date')}, "
            f"в наличии {c.get('quantity')}")
    taken = {c["id"] for c in good}
    for c in coins:
        if c.get("id") not in taken:
            why = reject_reason(c, flt, today, soon) or "не вошла в число нужных монет"
            log(f"пропустил бы #{c.get('id')} {c.get('name')}: {why}")
    log(f"подходит монет: {len(good)} из {len(coins)}")
    return 0


def main() -> int:
    args = parse_args()
    if args.dry_run:
        return dry_run(args)

    if args.serve and LinkClient.find():
        log("бот уже работает")
        return 4
    state = BotState()
    commands: queue.Queue = queue.Queue()
    add_log_sink(state.log)
    open_log_file()
    link = LinkServer(state, commands) if args.serve else None

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        hunt = Hunt(p, state, commands, headless=bool(os.environ.get("KAZCOINS_HEADLESS")))
        code = 0
        try:
            hunt.open(resolve_profile(args), args.channel)
            if args.serve or args.browser_only:
                while True:
                    hunt.run(parse_args(hunt.idle()))
            hunt.run(args)
        except CannotOpen as e:
            state.update(stage="error", message=str(e))
            notify("kazcoins", str(e))
            code = 2
        except StopHunt:
            state.update(stage="stopped", message="Остановлено")
            log("остановлено")
        except BrowserGone:
            if state.get("stage") != "finished":
                state.update(stage="stopped", message="Окно Chrome закрыто, поиск остановлен")
                notify("kazcoins", "Окно Chrome закрыто, поиск остановлен")
        except KeyboardInterrupt:
            log("остановлено")
        except Exception as e:
            state.update(stage="error", message="Бот остановился из-за ошибки. Сохраните лог")
            notify("kazcoins", "Бот остановился из-за ошибки. Сохраните лог")
            log("ошибка:", type(e).__name__, e)
            code = 1
        finally:
            hunt.close()
            if link:
                hunt_linger(link)
    return code


def hunt_linger(link: LinkServer, seconds: float = 3):
    """Даёт пульту прочитать последнее состояние, потом закрывает связь."""
    import time
    time.sleep(seconds)
    link.close()


if __name__ == "__main__":
    sys.exit(main())
