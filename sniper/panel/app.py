"""Окно пульта на NiceGUI."""

from __future__ import annotations

import asyncio
import math
from dataclasses import asdict, replace
from pathlib import Path

from nicegui import app, run, ui

from kazbot import VERSION
from kazbot.osutil import find_browser, home

from . import report, view
from .botproc import OVER, BotError, BotProc
from .catalogue import Catalogue
from .settings import ABOUT, BUILTIN, Settings, Store

AGES = {0: "сегодня", 30: "30 дней", 365: "год", 4000: "любое время", -1: "своё число дней"}
MODES = {"rare": "Новые, по дате выпуска", "mintage": "Редкие, по тиражу", "name": "По названию",
         "id": "По номеру", "any": "Все, что есть в наличии"}
ORDER = {"new": "новые", "mintage": "с малым тиражом", "count": "которых дадут больше", "cheap": "дешёвые"}
BRANCHES = {"one": "Первый доступный, один на всё", "best": "Где монет больше, один на всё",
            "many": "Где монет больше, недостающее из других", "fixed": "Конкретный филиал",
            "any": "Свой для каждой монеты"}

HOURS = {"shop": "Всё время, пока магазин открыт", "own": "В свои часы"}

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
                self.list_box = ui.element("div")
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
        ui.html('<h2 class="part">Филиал</h2>', sanitize=False)
        self._add(ui.radio(BRANCHES).props("dense").classes("gap-1").bind_value(s, "branch_mode"))
        self.branch = ui.select([], label="Название или его часть", with_input=True, clearable=True,
                                new_value_mode="add-unique",
                                on_change=lambda e: setattr(s, "branch", e.value or "")) \
            .props("outlined dense options-dense hide-bottom-space").classes("w-full q-mt-sm") \
            .bind_visibility_from(s, "branch_mode", value="fixed")
        self._add(self.branch, "branch")
        ui.label("Каждый филиал это отдельный заказ. На оплату всех около 15 минут").classes("hint q-mt-xs") \
            .bind_visibility_from(s, "branch_mode", backward=lambda m: m in ("any", "many"))

    def _start(self):
        ui.html('<h2 class="part">Когда работать</h2>', sanitize=False)
        self._add(ui.radio(HOURS).props("dense").classes("gap-1").bind_value(self.p.s, "hours"))
        with ui.element("div").classes("pair q-mt-sm").bind_visibility_from(self.p.s, "hours", value="own"):
            ui.label("По Астане")
            with ui.row().classes("items-center no-wrap gap-2"):
                for word, field, text, label in (("с", "at", "10:00", "Время старта"),
                                                 ("до", "until", "13:00", "Время окончания")):
                    ui.label(word)
                    self._add(ui.input(placeholder=text)
                              .props(f'outlined dense hide-bottom-space mask="##:##" aria-label="{label}"')
                              .style("width: 84px").bind_value(self.p.s, field), field)
        self.plan = ui.label().classes("hint q-mt-xs")
        self._add(ui.checkbox("После оплаты искать дальше").bind_value(self.p.s, "keep_on")
                  .props("dense").classes("q-mt-sm"))

    def _more(self):
        s = self.p.s
        with ui.expansion("Дополнительно").props("dense dense-toggle").classes("w-full q-mt-md") as self.more:
            with ui.column().classes("w-full gap-3 q-pt-sm"):
                self._number("После первой монеты искать, мин", "after_first_minutes",
                             "На оплату около 15 минут с первой монеты")
                self._number("Проверять каталог каждые, мс", "interval_ms", "Не меньше 1000")
                self._number("Проверка перед стартом, сек", "preflight_sec")
                self._add(ui.checkbox("Не делать проверку").bind_value(s, "skip_preflight").props("dense"))
                self._add(ui.checkbox("Не ждать старта, искать сразу").bind_value(s, "no_wait").props("dense")
                          .bind_visibility_from(s, "hours", value="own"))
                self._add(ui.checkbox("Пробовать монеты только для мобильного приложения")
                          .bind_value(s, "include_app_only").props("dense"))
                self._add(ui.radio({"chrome": "Chrome", "msedge": "Edge"}).props("dense inline")
                          .bind_value(s, "channel"))
                self._add(ui.input("Папка профиля Chrome", placeholder="~/kazcoins-profile")
                          .props("outlined dense").classes("w-full").bind_value(s, "profile"))
        self.advanced = {"after_first_minutes", "interval_ms", "preflight_sec"}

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
                self.checks = ui.element("div").classes("checks")

    def _log(self):
        with ui.element("div").classes("w-full").style("display: flex; flex-direction: column; flex: 1 0 auto"):
            with ui.element("div").classes("list-head q-mb-xs"):
                ui.html("<h2>Лог</h2>", sanitize=False).style("flex: 1")
                ui.button("Сохранить лог", on_click=self._save_log).props("flat dense")
            self.log = ui.log(max_lines=300).classes("log")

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
        self.trouble.set_text(trouble)
        self.trouble.set_visibility(bool(trouble))
        self._draw_checks(st)
        self._draw_basket(st)
        self._draw_coins(st)

        lines = [x for x in p.bot.log if x["seq"] > self.log_seq or x["seq"] < self.log_seq - 500]
        if p.bot.log and p.bot.log[-1]["seq"] < self.log_seq:
            lines = p.bot.log                               # бот перезапущен, счёт начался заново
        for x in lines:
            self.log.push(f"{x['time']}  {x['text']}")
        if p.bot.log:
            self.log_seq = p.bot.log[-1]["seq"]

        busy, paying = p.busy, bool(st and st["stage"] == "checkout")
        go_on = paying and st["can_go_on"]
        if self._changed("busy", (busy, paying, go_on)):
            for c in self.controls:
                c.set_enabled(not busy)
            self.enter.set_enabled(not busy)
            self.test.set_enabled(not busy)
            self.shell.classes(add="locked" if busy else "", remove="" if busy else "locked")
            self.go.set_text("Искать дальше" if go_on else "Оплатите в Chrome" if paying else
                             "Остановить" if busy else "Запустить")
            self.go.set_enabled(go_on or not paying)
            self.go.props("color=ink-2" if busy else "color=primary")

        self.plan.set_text("" if busy else view.planned_start(s, hours=p.cat.hours))
        endless = s.qty == "max" and not s.budget
        self.many_hint.set_text("Без суммы может набраться на миллионы тенге. Сколько выйдет, покажет "
                                "«Тест без покупки»" if endless else "Доставка сюда не входит")
        self.many_hint.set_visibility(bool(endless or s.budget))
        custom = self.age.value == -1
        self.age_days.set_visibility(custom)
        self.age_hint.set_visibility(self.age.value == 4000)
        if not custom and self.age.value != s.max_age_days:
            self.age.set_value(self._age_choice())
        if self._changed("branches", (tuple(p.cat.cities), s.branch)):
            self.branch.set_options(sorted({*p.cat.cities, s.branch} - {""}), value=s.branch or None)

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
            site = "site_down" if st["problem"] else "ok"
        login = st["login"] if st and st["stage"] not in OVER else None
        items = [("Chrome установлен" if self.p.chrome else "Chrome не найден", self.p.chrome),
                 ({"ok": "Сайт отвечает", "unknown": "Проверяю сайт"}.get(site, "Сайт не отвечает"),
                  {"ok": True, "unknown": None}.get(site, False)),
                 ({True: "Вход выполнен", False: "Нет входа", None: "Вход не проверен"}[login], login)]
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
                    ui.label(f"{c['name']}, {c['qty']} шт., {c['branch']}")
            if not cart:
                return
            ui.label("В корзине" if st["added"] else "Возможно, в корзине").classes("title")
            for c in st["added"]:
                ui.label(f"{c['name']}, {c['qty']} шт., {c['branch']}")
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

    def _draw_coins(self, st):
        running = view.search_began(st)
        cat, s = self.p.cat, self.p.s
        if running:
            coins = st["found"]
            why = {c["id"]: c["reason"] for c in [*st["left"], *st["failed"]]}
        else:
            coins = [] if s.errors() else cat.matches(s)
            why = {}
        key = (running, self.p.busy, [(c["id"], c.get("quantity"), why.get(c["id"])) for c in coins],
               cat.at, cat.site, cat.wait_s() > 0, s.mode)
        if not self._changed("coins", key):
            return
        self.list_box.clear()
        with self.list_box:
            with ui.element("div").classes("list-head"):
                ui.html(f"<h2>{'Найдено' if running else 'Подходят сейчас'}</h2>", sanitize=False)
                ui.label(f"каталог от {cat.at:%d.%m, %H:%M}" if cat.at and not running else "").classes("hint")
                if not self.p.busy:
                    b = ui.button("Обновить", on_click=self._refresh_catalogue).props("flat dense")
                    b.set_enabled(cat.wait_s() == 0)
            if not coins:
                ui.label("Пока ничего не нашлось" if running else
                         "Каталог ещё не загружен" if not cat.coins else
                         "Ни одна монета каталога не подходит. Измените настройки слева").classes("hint q-mt-xs")
            for c in coins:
                with ui.element("div").classes("coin-row"):
                    ui.label(f"#{c['id']}").classes("num")
                    with ui.element("div"):
                        ui.label(c.get("name") or "Без названия").classes("name")
                        if s.mode == "mintage":
                            ui.label(f"тираж {c.get('circulation')}").classes("hint")
                        if why.get(c["id"]):
                            ui.label(why[c["id"]]).classes("hint")
                    ui.label(view.day(c.get("prod_date"))).classes("date")
                    ui.label(view.money(c.get("price"))).classes("price")
                    n = c.get("quantity") or 0
                    ui.label("в наличии" if n > 0 else "нет в наличии").classes("stock" + ("" if n > 0 else " none"))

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
            ui.notify("Исправьте отмеченные поля", type="negative")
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
        await self._command(self.p.bot.login, replace(self.p.s))

    async def _go(self):
        st = self.p.bot.last
        if st and st["stage"] == "checkout":
            await self._command(self.p.bot.go_on, launch=False)
        elif self.p.busy:
            await self._command(self.p.bot.stop, launch=False)
        elif self._show_errors():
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
