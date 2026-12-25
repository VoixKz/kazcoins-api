"""Окно пульта на NiceGUI."""

from __future__ import annotations

import asyncio
import math
import sys
from dataclasses import asdict, replace
from pathlib import Path

from nicegui import app, run, ui

from kazbot import VERSION
from kazbot.osutil import find_browser, home
from kazbot.plan import city
from kazbot.schedule import clock_error

from . import report, view
from .botproc import OVER, BotError, BotProc
from .catalogue import Catalogue, metal
from .settings import ABOUT, BUILTIN, MOST_PIECES, Settings, Store

AGES = {0: "сегодня", 30: "30 дней", 365: "год", 4000: "любое время", -1: "своё число дней"}
MODES = {"pick": "Отмеченные в каталоге", "rare": "Новые, по дате выпуска", "mintage": "Редкие, по тиражу", "name": "По названию",
         "id": "По номеру", "any": "Все, что есть в наличии"}
ORDER = {"new": "новые", "mintage": "с малым тиражом", "count": "которых дадут больше", "cheap": "дешёвые"}
# Название, а со второй строки пояснение
BRANCHES = {"one": "Любой, лишь бы быстрее\nПервый, где монета есть. Остальные монеты берёт там же",
            "best": "Один, где монет больше\nСравнит филиалы и соберёт всё одним заказом",
            "many": "Несколько, чтобы купить больше\nЧего нет в главном филиале, возьмёт в других. "
                    "Каждый филиал это отдельный заказ, на оплату всех около 15 минут",
            "fixed": "Только тот, что выберу я\nЕсли монеты в нём нет, бот её пропустит"}
WITH_NOTE = """<div>{{ props.label.split("\\n")[0] }}</div><div class="hint">{{ props.label.split("\\n")[1] }}</div>"""

SHOW = {"all": "Все монеты", "stock": "В наличии", "fit": "Подходят под настройки", "picked": "Отмеченные"}
SORT = {"new": "Сначала новые", "name": "По названию", "cheap": "Сначала дешёвые", "costly": "Сначала дорогие",
        "mintage": "С малым тиражом"}
R = 97                                   # радиус насечек монеты
STEP = 2 * math.pi * R / view.REEDS


def coin_svg(lit: int) -> str:
    """Монета с насечками по ребру. Первые lit насечек горят."""
    reed, gap = STEP * 0.42, STEP * 0.58
    lit_dash = " ".join([f"{reed:.3f} {gap:.3f}"] * lit) + f" 0 {2 * math.pi * R:.1f}"
    turn = 'transform="rotate(-90 104 104)"'
    return (f'<svg viewBox="0 0 208 208" aria-hidden="true"><g class="spin">'
            f'<circle class="reeds" cx="104" cy="104" r="{R}" {turn} stroke-dasharray="{reed:.3f} {gap:.3f}"/>'
            f'<circle class="reeds lit" cx="104" cy="104" r="{R}" {turn} stroke-dasharray="{lit_dash}"/></g>'
            '<circle class="face" cx="104" cy="104" r="86"/>'
            '<circle class="rim" cx="104" cy="104" r="80"/></svg>')


class Panel:
    """Общее для всех открытых окон: настройки, бот, каталог."""

    def __init__(self):
        self.store = Store(home())
        self.s = self.store.load()
        self.bot = BotProc()
        self.cat = Catalogue()
        self.chrome = True
        self.pending = False             # команда отправлена, бот ещё не ответил

    async def watch_bot(self):
        while True:
            try:
                await run.io_bound(self.bot.poll)
            except Exception:
                pass
            await asyncio.sleep(0.4)

    async def look_around(self):
        self.chrome = bool(find_browser(self.s.channel))
        await run.io_bound(self.cat.refresh)
        while True:
            if not self.busy:
                await run.io_bound(self.cat.look_hours)
            await asyncio.sleep(60)

    @property
    def busy(self) -> bool:
        st = self.bot.last
        return self.pending or bool(st and st["busy"] and st["stage"] not in OVER)


class View:
    def __init__(self, panel: Panel):
        self.p = panel
        self.controls: list = []         # блокируются на время работы
        self.fields: dict = {}           # поле настроек -> элемент, где показать ошибку
        self.shown: dict = {}            # что уже нарисовано, чтобы не перерисовывать зря
        self.log_seq = 0
        with ui.element("div").classes("shell") as self.shell:
            with ui.element("section").classes("setup"):
                with ui.element("div").classes("setup-scroll"):
                    self._presets()
                    self._what()
                    self._how_many()
                    self._branch()
                    self._start()
                    self._more()
                self._actions()
            with ui.element("section").classes("work"):
                self._now()
                self.basket = ui.element("div").classes("basket")
                with ui.element("div").classes("w-full"):
                    self.tabs = ui.tabs(value="coins").props("dense align=left :breakpoint=0 no-caps inline-label")
                    with self.tabs:
                        ui.tab("coins", label="Каталог")
                        ui.tab("log", label="Лог")
                    with ui.element("div").bind_visibility_from(self.tabs, "value", value="coins"):
                        self.found = ui.element("div").classes("found")
                        self._catalogue()
                    with ui.element("div").bind_visibility_from(self.tabs, "value", value="log"):
                        self._log()
        self.saved = asdict(self.p.s)
        self.refresh()
        ui.timer(0.5, self.refresh)

    # ------------------------------------------------------------ настройки

    def _add(self, element, field: str | None = None):
        self.controls.append(element)
        if field:
            self.fields[field] = element
        return element

    def _number(self, label: str, field: str, hint: str = ""):
        with ui.element("div").classes("pair"):
            ui.label(label)
            n = ui.number(value=getattr(self.p.s, field), step=1).props(
                f'outlined dense hide-bottom-space aria-label="{label}"')
            n.bind_value(self.p.s, field, forward=lambda v: int(v) if v is not None else None)
            self._add(n, field)
            if hint:
                ui.label(hint).classes("hint")
        return n

    def _presets(self):
        with ui.row().classes("w-full items-end no-wrap gap-2"):
            self.preset = self._add(ui.select(self.p.store.names(), label="Пресет", value=None,
                                              on_change=self._apply_preset)
                                    .props("outlined dense options-dense").classes("grow"))
            self._add(ui.button("Сохранить как…", on_click=self._save_dialog).props("flat dense"))
            self.drop = self._add(ui.button(icon="delete_outline", on_click=self._delete_preset)
                                  .props('flat dense aria-label="Удалить пресет"'))
            self.drop.set_visibility(False)
        self.about = ui.label().classes("hint q-mt-xs")

    def _what(self):
        s = self.p.s
        ui.html('<h2 class="part">Что ловить</h2>', sanitize=False)
        self._add(ui.radio(MODES).props("dense").classes("gap-1").bind_value(s, "mode"))
        with ui.element("div").classes("w-full q-mt-sm"):
            self.pick_hint = ui.label().classes("hint").bind_visibility_from(s, "mode", value="pick")
            with ui.element("div").classes("pair").bind_visibility_from(s, "mode", value="rare"):
                ui.label("Выпущены за")
                self.age = self._add(ui.select(AGES, value=self._age_choice(), on_change=self._age_changed)
                                     .props('outlined dense options-dense aria-label="Выпущены за"')
                                     .style("width: 184px"))
                self.age_hint = ui.label("Подойдёт почти весь каталог, бот возьмёт самые свежие").classes("hint")
                self.age_days = ui.number(value=s.max_age_days, step=1).props(
                    'outlined dense hide-bottom-space suffix="дней" aria-label="Сколько дней"')
                self.age_days.bind_value(s, "max_age_days", forward=lambda v: int(v) if v is not None else None)
                self._add(self.age_days, "max_age_days")
            with ui.element("div").classes("pair").bind_visibility_from(s, "mode", value="mintage"):
                ui.label("Тираж не больше")
                n = ui.number(value=s.max_mintage, step=100).props(
                    'outlined dense hide-bottom-space aria-label="Тираж не больше"')
                n.bind_value(s, "max_mintage", forward=lambda v: int(v) if v is not None else None)
                self._add(n, "max_mintage")
            self._add(ui.input("Слова из названия", placeholder="FIFA, Olympic")
                      .props("outlined dense hide-bottom-space").classes("w-full")
                      .bind_value(s, "watch").bind_visibility_from(s, "mode", value="name"), "watch")
            num = ui.number("Номер монеты", placeholder="742", step=1).props("outlined dense hide-bottom-space")
            num.bind_value(s, "watch_id", forward=lambda v: int(v) if v else None)
            num.bind_visibility_from(s, "mode", value="id")
            self._add(num, "watch_id")
        with ui.element("div").classes("pair q-mt-sm").bind_visibility_from(
                s, "mode", backward=lambda m: m != "id"):
            ui.label("Сначала брать")
            self._add(ui.select(ORDER).props('outlined dense options-dense aria-label="Сначала брать"')
                      .style("width: 208px").bind_value(s, "order"))

    def _how_many(self):
        ui.html('<h2 class="part">Сколько</h2>', sanitize=False)
        with ui.element("div").classes("w-full").bind_visibility_from(
                self.p.s, "mode", backward=lambda m: m != "pick"):
            self._number("Разных монет", "top")
            with ui.element("div").classes("pair q-mt-sm"):
                ui.label("Каждой")
                self._add(ui.radio({"1": "1 штуку", "max": "до лимита"}).props("dense inline")
                          .bind_value(self.p.s, "qty"))
        with ui.element("div").classes("pair q-mt-sm"):
            ui.label("Не дороже")
            n = ui.number(value=self.p.s.budget or None, step=10000, placeholder="без ограничения").props(
                'outlined dense hide-bottom-space suffix="₸" aria-label="Не дороже"').style("width: 184px")
            n.bind_value(self.p.s, "budget", forward=lambda v: int(v) if v else 0, backward=lambda v: v or None)
            self._add(n, "budget")
        self.many_hint = ui.label().classes("hint q-mt-xs")

    def _branch(self):
        s = self.p.s
        ui.html('<h2 class="part">Из какого филиала покупать</h2>', sanitize=False)
        with self._add(ui.radio(BRANCHES).props("dense").classes("noted").bind_value(s, "branch_mode")) as radio:
            radio.add_slot("label", WITH_NOTE)
        self.branch = ui.select({}, label="Филиал", on_change=lambda e: setattr(s, "branch", e.value or "")) \
            .props("outlined dense options-dense hide-bottom-space").classes("w-full q-mt-sm") \
            .bind_visibility_from(s, "branch_mode", value="fixed")
        self._add(self.branch, "branch")

    def _start(self):
        ui.html('<h2 class="part">Когда работать</h2>', sanitize=False)
        ui.label("В любое время, пока магазин открыт. Запускать можно заранее или посреди дня")
        self.plan = ui.label().classes("hint q-mt-xs")
        ui.label("Под одним входом запускайте бота только на одном компьютере: корзина у вас одна на всех") \
            .classes("hint q-mt-xs")
        self._add(ui.checkbox("После оплаты искать дальше").bind_value(self.p.s, "keep_on")
                  .props("dense").classes("q-mt-sm"))

    def _more(self):
        s = self.p.s
        with ui.expansion("Дополнительно").props("dense dense-toggle").classes("w-full q-mt-md") as self.more:
            with ui.column().classes("w-full gap-3 q-pt-sm"):
                with ui.element("div").classes("pair"):
                    ui.label("Таймер от запуска")
                    n = ui.number(value=s.timer or None, step=5, placeholder="без таймера").props(
                        'outlined dense hide-bottom-space suffix="мин" aria-label="Таймер от запуска"')
                    n.style("width: 156px").bind_value(s, "timer", forward=lambda v: int(v) if v else 0,
                                                       backward=lambda v: v or None)
                    self._add(n, "timer")
                    ui.label("Идёт с нажатия «Запустить», даже если магазин ещё закрыт. Бот остановится, "
                             "когда всё куплено или время вышло").classes("hint")
                self._number("После первой монеты искать ещё, мин", "after_first_minutes",
                             "0: взять всё, что есть сейчас, и сразу открыть корзину. На оплату около 15 минут")
                self._number("Проверять каталог каждые, мс", "interval_ms", "Не меньше 1000")
                self._number("Проверка перед стартом, сек", "preflight_sec")
                self._add(ui.checkbox("Не делать проверку").bind_value(s, "skip_preflight").props("dense"))
                self._add(ui.checkbox("Пробовать монеты только для мобильного приложения")
                          .bind_value(s, "include_app_only").props("dense"))
                self._add(ui.radio({"chrome": "Chrome", "msedge": "Edge"}).props("dense inline")
                          .bind_value(s, "channel"))
                self._add(ui.input("Папка профиля Chrome", placeholder="~/kazcoins-profile")
                          .props("outlined dense").classes("w-full").bind_value(s, "profile"))
        self.advanced = {"timer", "after_first_minutes", "interval_ms", "preflight_sec"}

    def _actions(self):
        with ui.element("div").classes("setup-actions"):
            with ui.row().classes("w-full no-wrap gap-2"):
                self.enter = ui.button("Войти", on_click=self._login).props("outline")
                self.test = ui.button("Тест без покупки", on_click=self._rehearse).props("outline").classes("grow")
            self.go = ui.button("Запустить", on_click=self._go).props("unelevated size=lg") \
                .classes("w-full q-mt-sm")

    # ------------------------------------------------------------ состояние

    def _now(self):
        with ui.element("div").classes("now"):
            with ui.element("div").classes("coin") as self.coin:
                self.svg = ui.html("", sanitize=False)
                with ui.element("div").classes("coin-text"):
                    self.time = ui.label().classes("coin-time")
                    self.caption = ui.label().classes("coin-caption")
            with ui.element("div").props('aria-live="polite"'):
                self.headline = ui.label().classes("headline")
                self.explain = ui.label().classes("explain")
                self.trouble = ui.label().classes("trouble")
                self.notice = ui.label().classes("notice")
                self.checks = ui.element("div").classes("checks")

    def _log(self):
        with ui.element("div").classes("list-head q-my-sm"):
            ui.label("Что делал бот").classes("hint")
            ui.button("Сохранить лог", on_click=self._save_log).props("flat dense")
        self.log = ui.log(max_lines=300).classes("log")

    def _catalogue(self):
        with ui.element("div").classes("tools"):
            self.query = ui.input(placeholder="Название, металл или номер") \
                .props('outlined dense clearable debounce=150 aria-label="Поиск монеты"')
            with self.query.add_slot("prepend"):
                ui.icon("search").props("size=20px")
            self.show = ui.select(SHOW, value="all").props('outlined dense options-dense aria-label="Какие показать"')
            self.sort = ui.select(SORT, value="new").props('outlined dense options-dense aria-label="Порядок"')
        with ui.element("div").classes("chosen") as self.chosen:
            self.chosen_text = ui.label()
            self.use = ui.button("Покупать отмеченные", on_click=lambda: setattr(self.p.s, "mode", "pick")) \
                .props("flat dense")
            self.clear = ui.button("Снять все", on_click=lambda: setattr(self.p.s, "picks", {})).props("flat dense")
        with ui.element("div").classes("list-head"):
            self.stamp = ui.label().classes("hint")
            self.again = ui.button("Обновить", on_click=self._refresh_catalogue).props("flat dense")
        self.rows_box = ui.element("div").classes("rows")
        self.rows: dict = {}             # номер монеты -> (строка, галочка, штуки, подпись о лимите)

    def _changed(self, key: str, value) -> bool:
        if self.shown.get(key) == value:
            return False
        self.shown[key] = value
        return True

    def refresh(self):
        p, s, st = self.p, self.p.s, self.p.bot.last

        d = view.dial(st)
        if self._changed("svg", (d.lit, d.kind)):
            self.svg.set_content(coin_svg(d.lit))
            self.coin.classes(replace=f"coin {d.kind}")
        self.time.set_text(d.text)
        self.time.classes(add="long" if len(d.text) > 5 else "", remove="" if len(d.text) > 5 else "long")
        self.caption.set_text(d.caption)

        title, text = view.headline(st)
        if p.pending and not (st and st["busy"]):
            title, text = "Запускаю", ""
        self.headline.set_text(title)
        self.explain.set_text(text)
        trouble = (st or {}).get("problem") or p.cat.problem
        if not p.chrome:
            trouble = "Не найден Google Chrome. Установите его и откройте программу снова"
        trouble = trouble or view.login_ends_early(st, hours=p.cat.hours) or \
            view.clock_text(clock_error() or (st or {}).get("clock") or 0, sys.platform.startswith("win"))
        self.trouble.set_text(trouble)
        self.trouble.set_visibility(bool(trouble))
        text = view.announcement(st, p.cat.hours)
        self.notice.set_text(text)
        self.notice.set_visibility(bool(text))
        self._draw_checks(st)
        self._draw_basket(st)
        p.cat.limits.update({int(i): n for i, n in ((st or {}).get("limits") or {}).items()})
        self._draw_found(st)
        self._draw_catalogue()
        self._draw_picks()

        lines = [x for x in p.bot.log if x["seq"] > self.log_seq or x["seq"] < self.log_seq - 500]
        if p.bot.log and p.bot.log[-1]["seq"] < self.log_seq:
            lines = p.bot.log                               # бот перезапущен, счёт начался заново
        for x in lines:
            self.log.push(f"{x['time']}  {x['text']}")
        if p.bot.log:
            self.log_seq = p.bot.log[-1]["seq"]

        busy, paying = p.busy, bool(st and st["stage"] == "checkout")
        go_on = paying and st["can_go_on"]
        alive = bool(st) and st["stage"] not in OVER
        logged = alive and bool(st["login"])
        can_enter = not busy or alive and not p.pending and st["stage"] in ("login", "waiting", "searching") \
            and not view.has_cart(st)
        if self._changed("enter", (logged, can_enter)):
            self.enter.set_text("Войти заново" if logged else "Войти")
            self.enter.set_enabled(can_enter)
        if self._changed("busy", (busy, paying, go_on)):
            for c in self.controls:
                c.set_enabled(not busy)
            self.test.set_enabled(not busy)
            self.shell.classes(add="locked" if busy else "", remove="" if busy else "locked")
            self.go.set_text("Искать дальше" if go_on else "Оплатите в Chrome" if paying else
                             "Остановить" if busy else "Запустить")
            self.go.set_enabled(go_on or not paying)
            self.go.props("color=ink-2" if busy else "color=primary")

        self.plan.set_text("" if busy else view.planned_start(s, hours=p.cat.hours))
        endless = s.qty == "max" and not s.budget and s.mode != "pick"
        self.many_hint.set_text("Без суммы может набраться на миллионы тенге. Сколько выйдет, покажет "
                                "«Тест без покупки»" if endless else "Доставка сюда не входит")
        self.many_hint.set_visibility(bool(endless or s.budget))
        custom = self.age.value == -1
        self.age_days.set_visibility(custom)
        self.age_hint.set_visibility(self.age.value == 4000)
        if not custom and self.age.value != s.max_age_days:
            self.age.set_value(self._age_choice())
        if self._changed("branches", (sorted(p.cat.branches), s.branch)):
            names = sorted({*p.cat.branches, s.branch} - {""}, key=city)
            self.branch.set_options({b: city(b) for b in names}, value=s.branch or None)

        now = asdict(s)
        if now != self.saved:
            self.saved = now
            p.store.save(s)
            self._show_errors(only_clear=True)
            name = self.preset.value
            if name and any(now[k] != v for k, v in p.store.fields_of(name).items()):
                self.preset.set_value(None)
        self.about.set_text(ABOUT.get(self.preset.value, ""))
        self.about.set_visibility(self.preset.value in ABOUT)
        self.drop.set_visibility(bool(self.preset.value) and self.preset.value not in BUILTIN)

    def _draw_checks(self, st):
        site = self.p.cat.site
        if st and st["busy"]:
            site = "ok" if view.site_answers(st["problem"]) else "site_down"
        items = [("Chrome установлен" if self.p.chrome else "Chrome не найден", self.p.chrome),
                 ({"ok": "Сайт отвечает", "unknown": "Проверяю сайт"}.get(site, "Сайт не отвечает"),
                  {"ok": True, "unknown": None}.get(site, False)),
                 view.login_text(st if st and st["stage"] not in OVER else None)]
        if not self._changed("checks", items):
            return
        self.checks.clear()
        with self.checks:
            for text, ok in items:
                with ui.element("div").classes("check " + {True: "yes", False: "no", None: ""}[ok]):
                    ui.icon({True: "check_circle", False: "error_outline", None: "radio_button_unchecked"}[ok])
                    ui.label(text)

    def _draw_basket(self, st):
        cart, done = view.has_cart(st), st["done"] if st else []
        self.basket.set_visibility(bool(cart or done))
        if not (cart or done) or not self._changed(
                "basket", (st["added"], st["unsure"], st["stage"], st["failed"], len(done))):
            return
        self.basket.clear()
        with self.basket:
            if done:
                ui.label("Раньше за этот запуск").classes("title")
                for c in done:
                    ui.label(f"{c['name']}, {c['qty']} шт., {view.where(c)}")
            if not cart:
                return
            ui.label("В корзине" if st["added"] else "Возможно, в корзине").classes("title")
            for c in st["added"]:
                ui.label(f"{c['name']}, {c['qty']} шт., {view.where(c)}")
            total, orders = view.cart_total(st)
            if total:
                ui.label(total).classes("text-weight-bold q-mt-xs")
            if orders:
                ui.label(orders).classes("q-mt-xs").style("max-width: 62ch")
            if st["unsure"]:
                for c in st["failed"]:
                    if "проверьте корзину" in c["reason"]:
                        ui.label(f"{c['name']}: {c['reason']}")
            if st["stage"] not in OVER:
                text = "Показать корзину" if st["stage"] == "checkout" else "Перейти к оплате"
                ui.button(text, on_click=self._checkout) \
                    .props("unelevated color=brass")

    def _draw_found(self, st):
        """Что бот нашёл за этот запуск и почему что-то не взял."""
        began = view.search_began(st)
        self.found.set_visibility(began)
        coins = st["found"] if began else []
        why = {c["id"]: c["reason"] for c in [*st["left"], *st["failed"]]} if began else {}
        if not self._changed("found", (began, [(c["id"], c.get("quantity"), why.get(c["id"])) for c in coins])):
            return
        self.found.clear()
        with self.found:
            ui.html("<h2>Найдено</h2>", sanitize=False)
            if not coins:
                ui.label("Пока ничего не нашлось").classes("hint")
            for c in coins:
                with ui.element("div").classes("coin-row plain"):
                    ui.label(f"#{c['id']}").classes("num")
                    ui.label(c.get("name") or "Без названия").classes("name")
                    ui.label(why.get(c["id"]) or view.money(c.get("price"))).classes("why hint")

    def _draw_catalogue(self):
        cat, s = self.p.cat, self.p.s
        words, show = self.query.value or "", self.show.value
        self.stamp.set_text(f"Сайт отдал {cat.at:%d.%m в %H:%M}, монет: {len(cat.coins)}" if cat.at else "")
        self.again.set_enabled(cat.wait_s() == 0)
        coins = cat.browse(words, show, self.sort.value, s)
        if not self._changed("coins", ([c["id"] for c in coins], cat.at, cat.site, bool(cat.coins))):
            return
        self.rows_box.clear()
        self.rows = {}
        with self.rows_box:
            if not coins:
                ui.label("Каталог ещё не загружен" if not cat.coins else
                         "Ничего не найдено. Измените поиск" if words.strip() else
                         {"picked": "Вы ещё ничего не отметили",
                          "fit": "Ни одна монета не подходит. Измените настройки",
                          "stock": "Сейчас в наличии нет ни одной монеты"}.get(show, "Каталог пуст")).classes("hint")
            for c in coins:
                self._coin_row(c)

    def _coin_row(self, c: dict):
        cid, name = c["id"], c.get("name") or "Без названия"
        made = c.get("circulation")
        about = [f"#{cid}", metal(c), f"тираж\u00a0{made:,}".replace(",", "\u00a0") if isinstance(made, int) and made > 0 else "",
                 f"выпуск\u00a0{view.day(c.get('prod_date'))}" if view.day(c.get("prod_date")) else ""]
        have = (c.get("quantity") or 0) > 0
        stock = ("не продаётся" if c.get("is_active") != 1 else
                 "только в приложении" if c.get("is_sale_mobile_app_only") == 1 else
                 "в наличии" if have else "нет в наличии")
        with ui.element("div").classes("coin-row pickable") as row:
            box = ui.checkbox(value=False, on_change=lambda e: self._pick(cid, e.value)) \
                .props(f'dense aria-label="{name.replace(chr(34), "")}"')
            with ui.element("div").classes("what").on("click", lambda: box.enabled and box.set_value(not box.value)):
                ui.label(name).classes("name")
                ui.label(", ".join(x for x in about if x)).classes("hint")
            ui.label(view.money(c.get("price"))).classes("price")
            ui.label(stock).classes("stock" + ("" if stock == "в наличии" else " none"))
            with ui.element("div").classes("pieces"):
                n = ui.number(value=None, min=1, step=1, on_change=lambda e: self._pieces(cid, e.value)) \
                    .props(f'outlined dense hide-bottom-space aria-label="Штук, {name.replace(chr(34), "")}"')
                limit = ui.label().classes("hint")
        self.rows[cid] = (row, box, n, limit, c)

    def _draw_picks(self):
        """Галочки и штуки. Строки не пересоздаёт, чтобы не сбить ввод."""
        s, busy, cat = self.p.s, self.p.busy, self.p.cat
        key = (s.picks, busy, dict(cat.limits), list(self.rows), cat.at, s.mode)
        if not self._changed("picks", key):
            return
        for cid, (row, box, n, label, coin) in self.rows.items():
            count, (limit, exact) = s.picks.get(str(cid)), cat.limit(coin)
            box.set_value(count is not None)
            box.set_enabled(not busy)
            n.set_visibility(count is not None)
            n.set_enabled(not busy)
            if count is not None and n.value != count:
                n.set_value(count)
            row.classes(add="on" if count else "", remove="" if count else "on")
            label.set_text("лимит исчерпан" if exact and not limit else
                           f"{'лимит' if exact else 'обычно до'} {limit}")
        text = view.picks_total(s, cat.coins)
        self.pick_hint.set_text(text or "Отметьте монеты в каталоге")
        self.chosen.set_visibility(bool(s.picks))
        other = s.mode != "pick"
        self.chosen_text.set_text(f"{text}. Но в настройках выбрано «{MODES[s.mode]}»" if other else text)
        self.use.set_visibility(other)
        self.use.set_enabled(not busy)
        self.clear.set_enabled(not busy)

    def _pick(self, cid: int, on: bool):
        s, key = self.p.s, str(cid)
        if on == (key in s.picks):
            return                          # галочку переставила программа, а не человек
        if on:
            limit, _ = self.p.cat.limit(self.rows[cid][-1])
            s.picks = {**s.picks, key: max(1, limit)}
            s.mode = "pick"
        else:
            s.picks = {i: n for i, n in s.picks.items() if i != key}

    def _pieces(self, cid: int, value):
        s, key = self.p.s, str(cid)
        if key not in s.picks or not value:
            return
        limit, exact = self.p.cat.limit(self.rows[cid][-1])
        n = max(1, min(int(value), limit if exact and limit else MOST_PIECES))
        s.picks = {**s.picks, key: n}
        if n != value:
            self.rows[cid][2].set_value(n)

    # ------------------------------------------------------------ действия

    def _age_choice(self) -> int:
        return self.p.s.max_age_days if self.p.s.max_age_days in AGES else -1

    def _age_changed(self, e):
        if e.value != -1:
            self.p.s.max_age_days = e.value
        elif self.p.s.max_age_days in AGES:
            self.p.s.max_age_days = 90

    def _apply_preset(self, e):
        changes = self.p.store.fields_of(e.value) if e.value else {}
        if not changes:
            return
        for name, value in changes.items():
            setattr(self.p.s, name, value)
        self.age.set_value(self._age_choice())
        self._show_errors(only_clear=True)

    def _save_dialog(self):
        with ui.dialog() as dlg, ui.card().style("min-width: 340px"):
            ui.label("Сохранить настройки как пресет").classes("text-weight-bold")
            name = ui.input("Название").props("outlined dense autofocus").classes("w-full")

            def save():
                try:
                    self.p.store.save_preset(name.value or "", self.p.s)
                except ValueError as err:
                    name.error = str(err)
                    return
                self.preset.set_options(self.p.store.names(), value=name.value.strip())
                dlg.close()
                ui.notify("Пресет сохранён")
            name.on("keydown.enter", save)
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=dlg.close).props("flat")
                ui.button("Сохранить", on_click=save).props("unelevated")
        dlg.open()

    async def _delete_preset(self):
        name = self.preset.value
        with ui.dialog() as dlg, ui.card():
            ui.label(f"Удалить пресет «{name}»?")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=lambda: dlg.submit(False)).props("flat")
                ui.button("Удалить", on_click=lambda: dlg.submit(True)).props("unelevated color=negative")
        if await dlg:
            self.p.store.delete_preset(name)
            self.preset.set_options(self.p.store.names(), value=None)

    def _show_errors(self, only_clear: bool = False) -> bool:
        errors = self.p.s.errors()
        for field, el in self.fields.items():
            if not (only_clear and field in errors and not el.error):
                el.error = errors.get(field)
        if errors and not only_clear:
            if self.advanced & set(errors):
                self.more.open()
            ui.notify(errors.get("picks") or "Исправьте отмеченные поля", type="negative")
        return not errors

    async def _command(self, action, *args, launch: bool = True):
        self.p.pending = launch
        try:
            await run.io_bound(action, *args)
            await run.io_bound(self.p.bot.poll)
        except BotError as e:
            ui.notify(str(e), type="negative", timeout=8000)
        finally:
            self.p.pending = False

    async def _login(self):
        await self._command(self.p.bot.login, replace(self.p.s), launch=not self.p.busy)

    async def _go(self):
        st = self.p.bot.last
        if st and st["stage"] == "checkout":
            await self._command(self.p.bot.go_on, launch=False)
        elif self.p.busy:
            await self._command(self.p.bot.stop, launch=False)
        elif self._show_errors():
            ui.run_javascript("document.querySelector('.work').scrollTo({top: 0, behavior: 'smooth'})")
            await self._command(self.p.bot.start, replace(self.p.s))

    async def _checkout(self):
        await self._command(self.p.bot.checkout, launch=False)

    async def _refresh_catalogue(self):
        await run.io_bound(self.p.cat.refresh)

    async def _rehearse(self):
        if not self._show_errors():
            return
        self.test.props(add="loading")
        try:
            await run.io_bound(self.p.cat.refresh)
            await run.io_bound(self.p.cat.learn, replace(self.p.s))
        finally:
            self.test.props(remove="loading")
        if not self.p.cat.coins:
            ui.notify(self.p.cat.problem or "Каталог не загрузился", type="negative")
            return
        plan, rest = self.p.cat.rehearsal(self.p.s)
        total, unknown = view.plan_total(plan, self.p.s)
        with ui.dialog() as dlg, ui.card().style("width: 640px; max-width: 94vw; max-height: 84vh"):
            ui.label("Тест без покупки").classes("text-h6")
            ui.label(f"По каталогу от {self.p.cat.at:%d.%m, %H:%M}. Ничего не добавлено в корзину").classes("hint")
            with ui.element("div").classes("w-full").style("overflow-y: auto"):
                ui.label(f"Бот добавил бы: {len(plan.steps)}").classes("text-weight-bold q-mt-sm")
                for text in (total, unknown):
                    if text:
                        ui.label(text).classes("q-mb-xs")
                for step in plan.steps:
                    c = step.coin
                    with ui.element("div").classes("coin-row plain"):
                        ui.label(f"#{c['id']}").classes("num")
                        ui.label(c.get("name") or "Без названия").classes("name")
                        ui.label(f"{step.count} шт. по {view.money(c.get('price'))}").classes("why")
                if rest:
                    ui.label(f"Пропустил бы: {len(rest)}").classes("text-weight-bold q-mt-md")
                for c, why in rest:
                    with ui.element("div").classes("coin-row plain"):
                        ui.label(f"#{c.get('id')}").classes("num")
                        ui.label(c.get("name") or "Без названия")
                        ui.label(why).classes("why hint")
            ui.button("Закрыть", on_click=dlg.close).props("flat").classes("self-end")
        dlg.open()

    async def _save_log(self):
        try:
            path = await run.io_bound(report.save, replace(self.p.s))
        except OSError as e:
            ui.notify(f"Лог не сохранился: {e.strerror}", type="negative")
            return
        ui.notify(f"Лог сохранён: {path.parent.name}/{path.name}", timeout=8000)


def setup() -> Panel:
    panel = Panel()

    @ui.page("/")
    def index():
        ui.colors(primary="#00687a", negative="#a8261c", brass="#8a6100", **{"ink-2": "#3a4c57"})
        ui.add_css(Path(__file__).with_name("style.css"))
        View(panel)

    async def begin():
        panel.tasks = [asyncio.create_task(panel.watch_bot()), asyncio.create_task(panel.look_around())]
    app.on_startup(begin)
    return panel
