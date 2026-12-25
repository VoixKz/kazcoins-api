"""Что написать на экране по состоянию бота. Без NiceGUI, чтобы проверять отдельно."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from kazbot.plan import BY_STOCK, city
from kazbot.schedule import notice, now_almaty, shop_start

from .settings import Settings

REEDS = 60


@dataclass
class Dial:
    """Монета-циферблат: крупный текст, подпись, сколько насечек горит, вид."""
    text: str
    caption: str
    lit: int
    kind: str = "idle"          # idle | wait | search | cart


TITLES = {
    "opening": "Открываю Chrome",
    "login": "Нужен вход",
    "ready": "Вход выполнен",
    "waiting": "Жду старта",
    "searching": "Ищу монеты",
    "adding": "Кладу монету в корзину",
    "finished": "Поиск закончен",
    "stopped": "Остановлено",
    "error": "Не получилось",
}


def clock(seconds: float) -> str:
    n = max(0, math.ceil(seconds))
    h, m, s = n // 3600, n // 60 % 60, n % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def _left(st: dict, key: str, now: datetime) -> float | None:
    raw = st.get(key)
    return (datetime.fromisoformat(raw) - now).total_seconds() if raw else None


def has_cart(st: dict | None) -> bool:
    return bool(st and (st["added"] or st["unsure"]))


def search_began(st: dict | None, now: datetime | None = None) -> bool:
    if not st or not st["busy"]:
        return False
    start = _left(st, "start_at", now or now_almaty())
    return start is not None and start <= 0


def dial(st: dict | None, now: datetime | None = None) -> Dial:
    now = now or now_almaty()
    if st:
        pay = _left(st, "cart_until", now)
        if has_cart(st) and pay is not None and st["stage"] not in ("finished", "stopped"):
            if pay <= 0:
                return Dial("00:00", "время резерва вышло", 0, "cart")
            return Dial(clock(pay), "примерно осталось на оплату",
                        max(1, min(REEDS, math.ceil(pay / 900 * REEDS))), "cart")
        if st["busy"]:
            timer = _left(st, "timer_until", now)
            # Магазин может открыться раньше срока, тогда бот уже ищет.
            start = None if st["stage"] in ("searching", "adding") else _left(st, "start_at", now)
            if timer is not None and st["stage"] in ("opening", "login", "waiting", "searching", "adding"):
                return Dial(clock(timer), "осталось по таймеру",
                            max(0, min(REEDS, math.ceil(timer / 60 / st["timer_min"] * REEDS))),
                            "wait" if start and start > 0 else "search")
            if start and start > 0:
                lit = math.ceil(start if start <= 60 else start / 60)
                return Dial(clock(start), "до старта", min(REEDS, lit), "wait")
            if st["stage"] in ("searching", "adding", "login"):
                return Dial(f"{now:%H:%M}", "идёт поиск", REEDS, "search")
    return Dial(f"{now:%H:%M}", "время в Астане", now.minute, "idle")


def headline(st: dict | None, now: datetime | None = None) -> tuple[str, str]:
    """(заголовок, пояснение)."""
    now = now or now_almaty()
    if not st:
        return "Бот не запущен", "Проверьте настройки и нажмите «Запустить». Войти можно заранее."
    if st["captcha"]:
        return "Нужна ваша помощь", ("Поставьте галочку «Я не робот» в окне Chrome. "
                                     "Без неё сайт не положит монету в корзину")
    stage = st["stage"]
    text = st["message"]
    ends = [datetime.fromisoformat(x) for x in (st["until"], st.get("timer_until")) if x]
    till = f"{min(ends):%H:%M}" if ends else ""
    if stage == "checkout":
        title = ("Монеты в корзине" if st["added"] else "Проверьте корзину" if st["unsure"] else
                 "Поиск закончен")
        if st["can_go_on"]:
            return title, f"{text}. Chrome не закрывайте: после оплаты буду искать дальше" + \
                (f" до {till}" if till else "")
        return title, ("" if text == title else text + ". ") + "Когда закончите, закройте Chrome"
    title = TITLES.get(stage, "")
    if stage == "login" and st["busy"] and not (_left(st, "start_at", now) or 0) > 0:
        title = "Нужен вход, иначе монеты не добавить"
    if stage == "waiting":
        title = st["start_text"] or title
        text = text or "Chrome не закрывайте. Компьютер сам не уснёт, но крышку ноутбука не опускайте"
        if st.get("timer_until"):
            text = f"До открытия {clock(_left(st, 'start_at', now) or 0)}. {text}"
    if not st["busy"] and stage == "login":
        text += ". Потом нажмите «Запустить»: без этого бот не ищет"
    if stage == "ready":
        text = text or "Бот ещё не ищет. Нажмите «Запустить»"
    more = _left(st, "search_until", now)
    if stage in ("searching", "adding") and more is not None and has_cart(st):
        text = f"Остальные монеты ищу ещё {clock(more)}"
    elif stage in ("searching", "adding") and till:
        text = text or (f"Ищу дальше до {till}. Прошлый заказ можно спокойно оплачивать" if st["done"] else
                        f"Работаю до {till}. Можно свернуть окно, но не закрывать Chrome")
    return title, "" if text.strip(".") == title else text


def login_text(st: dict | None) -> tuple[str, bool | None]:
    """(что известно о входе, хорошо ли это)."""
    if not st or st["login"] is None:
        return "Вход не проверен", None
    if not st["login"]:
        return "Нет входа", False
    until = st.get("login_until")
    return "Вход выполнен" + (f", действует до {datetime.fromisoformat(until):%H:%M}" if until else ""), True


def site_answers(problem: str) -> bool:
    """Беда с входом или корзиной не значит, что сайт не отвечает."""
    return not problem or problem.startswith(("Вход", "Войдите", "Сайт сам", "Сайт отвечает"))


def login_ends_early(st: dict | None, now: datetime | None = None, hours: dict | None = None) -> str:
    """Магазин ещё закрыт, а вход к открытию закончится."""
    now = now or now_almaty()
    if not st or not st["login"] or st["stage"] not in ("ready", "waiting") or not st.get("login_until"):
        return ""
    until, start = (datetime.fromisoformat(st[k]) if st.get(k) else None for k in ("login_until", "start_at"))
    if not start and hours:
        start = shop_start(now, hours)[0]
    if not start or start <= now or until >= start + timedelta(minutes=30):
        return ""
    return (f"Сайт держит вход один час, этот закончится в {until:%H:%M}. Войдите заново минут за десять "
            f"до открытия, в {start - timedelta(minutes=10):%H:%M}")


def clock_text(late: int, windows: bool) -> str:
    """Предупреждение о часах компьютера. late: на сколько секунд они отстают, меньше нуля: спешат."""
    if abs(late) < 90:
        return ""
    hours, minutes = divmod(round(abs(late) / 60), 60)
    size = " ".join(x for x in (f"{hours} ч" if hours else "", f"{minutes} мин" if minutes else "") if x)
    fix = ("Параметры, «Время и язык», часовой пояс (UTC+05:00) Астана, кнопка «Синхронизировать»" if windows else
           "Системные настройки, «Основные», «Дата и время», часовой пояс Астана")
    return (f"Часы компьютера {'отстают' if late > 0 else 'спешат'} на {size}. Бот работает по часам магазина, "
            f"но сайту и ЭЦП это может мешать. Исправьте: {fix}")


def announcement(st: dict | None, hours: dict | None) -> str:
    text = (st or {}).get("notice") if st and st["busy"] else notice(hours)
    return f"Объявление магазина: {text}" if text else ""


def planned_start(s: Settings, now: datetime | None = None, hours: dict | None = None) -> str:
    """Что будет, если нажать «Запустить» сейчас. hours: часы с сайта магазина."""
    now = now or now_almaty()
    target, _, text = shop_start(now, hours) if hours else (now, "", "Часы работы узнаю на сайте магазина")
    if s.errors().get("timer") or not s.timer:
        return text
    stop = now + timedelta(minutes=s.timer)
    if target >= stop:
        return f"{text}. Но таймер закончится раньше, в {stop:%H:%M}. Увеличьте его в «Дополнительно»"
    return f"{text}. Таймер остановит бота в {stop:%H:%M}"


def where(c: dict) -> str:
    """Филиалы монеты в корзине."""
    return ", ".join(map(city, c.get("branches") or [c["branch"]]))


def cart_total(st: dict) -> tuple[str, str]:
    """(сколько всего в корзине, предупреждение о разных заказах)."""
    pieces = sum(c["qty"] for c in st["added"])
    cost = sum(c["qty"] * (c.get("price") or 0) for c in st["added"])
    branches = list(dict.fromkeys(b for c in st["added"] for b in c.get("branches") or [c["branch"]]))
    total = f"Всего {pieces} шт. на {money(cost)}" if pieces else ""
    if len(branches) < 2:
        return total, ""
    main = st.get("branch") or branches[0]
    return total, (f"Филиалов: {len(branches)}, это разные заказы. Начните с «{city(main)}», там больше всего. "
                   "Если сайт не даст оплатить всё вместе, уберите из корзины остальные филиалы")


def picks_total(s: Settings, coins: list[dict]) -> str:
    """Сколько отмечено в каталоге и на какую сумму."""
    if not s.picks:
        return ""
    price = {str(c.get("id")): c.get("price") for c in coins}
    cost = sum(n * (price.get(i) or 0) for i, n in s.picks.items())
    return f"Отмечено монет: {len(s.picks)}, всего {sum(s.picks.values())} шт. на {money(cost)}"


LIMITS_NOTE = ("Точный лимит сайт показывает только после входа. Здесь обычные: золото и серебро 2, "
               "пруфлайк 5, остальные 10")


def plan_total(plan, s: Settings) -> tuple[str, str]:
    """(итог теста, что в нём неизвестно)."""
    if not plan.steps:
        return "", ""
    text = f"Всего {plan.pieces} шт. примерно на {money(plan.cost)}"
    guess = LIMITS_NOTE if s.qty == "max" or s.mode == "pick" else ""
    if s.branch_mode in BY_STOCK:
        if not plan.branches:
            return text, "Сайт не сказал, в каких филиалах есть монеты. Бот возьмёт первый доступный"
        text += f". Филиал: {city(plan.branches[0])}"
        if len(plan.branches) > 1:
            text += f", недостающее: {', '.join(map(city, plan.branches[1:]))}"
    elif s.branch_mode == "fixed":
        text += f". Филиал: {city(s.branch)}"
    return text, guess


def money(value) -> str:
    return f"{value:,}".replace(",", "\u00a0") + "\u00a0₸" if isinstance(value, int) else ""


def day(value) -> str:
    try:
        return f"{datetime.strptime(str(value)[:10], '%Y-%m-%d'):%d.%m.%Y}"
    except ValueError:
        return ""
