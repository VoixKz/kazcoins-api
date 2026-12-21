# Пульт для kazcoins sniper: план работ

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** окно, в котором можно выставить все настройки снайпера, запустить его и довести до собранной корзины, плюс исправления бота, без которых это окно обманывало бы.

**Architecture:** бот и пульт работают отдельными процессами. Бот (`sniper.py --serve`) держит Chrome, выполняет команды и отдаёт состояние через HTTP на 127.0.0.1 с одноразовым ключом; пульт опрашивает его и может переподключиться после перезапуска. Отбор монет, время старта и запросы к API вынесены в общие модули.

**Tech Stack:** Python 3.11+ (на Mac проекта 3.14), Playwright (sync), NiceGUI 4.2 + pywebview, pytest.

**Spec:** `docs/superpowers/specs/2026-12-22-sniper-gui-design.md`

## Global Constraints

- Не обходить reCAPTCHA, ЭЦП, оплату и лимит на человека. Флаг `--disable-blink-features=AutomationControlled` убрать.
- Данные уходят только на сайт магазина. Паролей и кук в настройках и логах нет.
- `python sniper.py` с флагами из `.bat` продолжает работать. `.exe` не собираем.
- Часовой пояс Астаны UTC+5. Интервал опроса в пульте не меньше 1000 мс.
- Профиль по умолчанию `~/kazcoins-profile`, данные программы в `~/.kazcoins-sniper/`.
- Переменные для тестов: `KAZCOINS_API`, `KAZCOINS_SITE`, `KAZCOINS_HOME`, `KAZCOINS_HEADLESS`, `KAZCOINS_QUIET`.
- Весь видимый текст на русском, формулировки ошибок из таблицы в описании.
- Не коммитить без просьбы владельца.

## Уточнения к описанию

- **Корзину бот не запрашивает сам, а читает ответы, которые сайт и так получает** (`/api/cart/add/{id}`, `/api/cart/v2`, `/api/cart/v2/count`). Не нужно угадывать, как сайт передаёт вход, и нет лишних запросов.
- **Если после нажатия «Add to cart» ответа нет, повтора не будет**, иначе монета добавится дважды. Бот просит проверить корзину и считает её непустой: Chrome сам не закрывает.
- Правило времени старта (сразу, если опоздали; пропуск выходных) действует и для `.bat`.

## Review Focus

- Компьютер проспал старт: бот начинает сразу после пробуждения. Задача 4.
- Файл настроек испорчен: пульт открывается с настройками по умолчанию. Задача 6.
- В каталоге пустые `quantity`, `prod_date`, `name`: отбор не падает. Задача 1.
- Закрыта вкладка бота, но не окно Chrome: бот открывает новую и продолжает. Задача 4.
- Двойное нажатие «Запустить» или второй пульт: бот остаётся один. Задача 6.

## Файлы

| Файл (в `sniper/`) | Отвечает за |
|---|---|
| `kazbot/api.py` | публичный API, диагностика связи |
| `kazbot/selection.py` | какая монета подходит и почему нет |
| `kazbot/schedule.py` | когда стартовать |
| `kazbot/osutil.py` | уведомления, сон, поиск Chrome, папка данных |
| `kazbot/shop_page.py` | работа со страницей монеты |
| `kazbot/hunt.py` | Chrome, вход, ожидание, поиск, корзина |
| `kazbot/link.py` | состояние бота и связь с пультом |
| `sniper.py` | флаги и запуск |
| `panel/settings.py`, `panel/botproc.py`, `panel/app.py`, `pult.py` | пульт |
| `tests/fake_shop.py`, `tests/test_*.py` | учебный магазин и проверки |

---

### Task 1: Отбор монет, время старта, API

**Produces:**
- `selection.Filter(rare_only=True, max_age_days=4000, watch=(), watch_id=None, include_app_only=False)`
- `selection.reject_reason(coin, flt, today: date, soon: set[int], need_stock=True) -> str | None`
- `selection.pick(coins, flt, today, soon, limit, exclude=frozenset(), need_stock=True) -> list[dict]`
- `schedule.next_start(now, at: str, max_minutes: int) -> tuple[datetime, str]`, второе: `"wait"` или `"now"`
- `api.catalogue()`, `api.working_hours()`, `api.soon_on_sale_ids()`, `api.cities()`, `api.diagnose() -> "ok" | "site_down" | "offline"`

- [ ] Тесты `test_selection.py`: срок строгий (`max_age_days=0` берёт только сегодняшнюю); анонс проходит при любом сроке; `is_sale_mobile_app_only` отсеивается без `include_app_only`; порядок от новых к старым; `limit` и `exclude`; монета с пустыми полями не роняет отбор; `need_stock=False` пропускает нулевой остаток.
- [ ] Тесты `test_schedule.py` (22.12.2026 вторник): 09:00 → сегодня 10:00 `wait`; 10:02 → `now`; 13:01 при 180 мин → завтра; пятница 14:00 → понедельник; суббота 10:30 → понедельник.
- [ ] Запустить, увидеть падение; написать модули; `pytest tests/test_selection.py tests/test_schedule.py` проходит.

### Task 2: Учебный магазин

**Produces:** `FakeShop()` как контекстный менеджер: `.url`, `.coins`, `.branches: dict[int, list[str]]`, `.cart: list[dict]`, `.add_mode: "ok" | "error" | "limit" | "login" | "silent"`, `.hits: list[str]`. Разметка повторяет селекторы бота: `.ant-modal`, `tbody tr` с кнопкой «+», `.ant-modal-footer button.ant-btn-primary` «Add to cart».

- [ ] Проверка: каталог отдаётся через `api.catalogue()` с `KAZCOINS_API`.

### Task 3: Страница монеты

**Consumes:** `FakeShop`. **Produces:** `shop_page.AddResult(status, qty, branch, reason)`, `status`: `"added" | "retry" | "never" | "unsure" | "login"`; `shop_page.add_to_cart(page, coin, want_qty, branch, pump, cart) -> AddResult`; `shop_page.CartWatch(ctx)` собирает ответы сайта.

- [ ] Тесты `test_shop_page.py` в Chrome без окна, по одному на `add_mode`: `ok` → `added` и выбранный филиал; `error` → `retry`; `limit` → `never`; `login` → `login`, а не `added`; `silent` → `unsure`. Ещё: заданного филиала нет → `retry` с его именем в причине; `qty` до лимита.

### Task 4: Охота

**Produces:** `hunt.Hunt(opts, state, commands)`: `.open()`, `.idle()`, `.run(opts) -> str`, `.close()`. Этапы `stage`: `opening, ready, login, waiting, searching, adding, checkout, finished, stopped, error`.

- [ ] Тесты `test_hunt.py`: Chrome открыт до старта; `any` даёт разные филиалы, `one` один; явный филиал главнее `any`; филиал закрепляется после успеха; 3 попытки, затем следующая монета, неудача не занимает место; без входа добавлений нет; после `after_first_minutes` открыта корзина; `stop` до первой монеты закрывает Chrome, после первой нет; чужая вкладка с `/checkout` прекращает поиск; бот не уводит вкладку с корзиной; закрытая вкладка бота не останавливает поиск; время старта в прошлом → сразу.

### Task 5: Связь и запуск

**Produces:** `link.BotState.update(**kw) / .log(text) / .snapshot(since) -> dict`; `link.LinkServer(state, commands)`; `link.LinkClient.find() -> LinkClient | None`, `.state(since)`, `.send(cmd, **data)`. Файл `~/.kazcoins-sniper/bot.json` с правами 0600. `sniper.py --serve`, `--after-first-minutes`, `--include-app-only`; `--dry-run` работает без Chrome.

- [ ] Тесты `test_link.py`: без ключа ответ 403; устаревший `bot.json` → `find()` вернёт `None`; второй клиент видит то же состояние.
- [ ] Тест `test_cli.py`: флаги из каждого `.bat` разбираются; `--dry-run` печатает монеты и завершается.

### Task 6: Настройки и процесс бота

**Produces:** `Settings` (dataclass) с `.to_args() -> list[str]`, `.to_filter() -> Filter`, `.errors() -> dict[str, str]`; `Store(home)` с `.load()`, `.save(s)`, `.presets()`, `.save_preset(name, s)`, `.delete_preset(name)`; `BotProc` с `.login(s)`, `.start(s)`, `.stop()`, `.checkout()`, `.poll() -> dict | None`.

- [ ] Тесты `test_settings.py`: каждая строка таблицы настроек превращается в нужный флаг и обратно читается `sniper.parse_args`; `25:00`, пустое название, интервал 200 дают ошибку у своего поля; испорченный JSON → настройки по умолчанию; встроенный пресет нельзя удалить.
- [ ] Тест `test_botproc.py`: два `start` подряд дают один процесс; новый `BotProc` подключается к работающему.

### Task 7: Пульт

- [ ] Экран по схеме из описания: настройки слева, состояние справа, блокировка на время работы, блок корзины с таймером, «Подходят сейчас», лог, «Сохранить лог», пресеты, «Тест без покупки».
- [ ] `test_panel.py`: пульт в режиме страницы на учебном магазине. Запуск → монеты в корзине → «Перейти к оплате»; ошибка у поля не даёт запустить; перезапуск пульта показывает ту же корзину.
- [ ] Посмотреть на экран глазами: обычное состояние, ожидание, корзина, ошибка, узкое окно.

### Task 8: Инструкции и запуск на Mac

- [ ] `start-pult.command`: первый запуск создаёт `.venv` и ставит зависимости, дальше сразу открывает окно.
- [ ] `run-watch.bat`: слово передаётся один раз, `.venv` включается.
- [ ] README: пульт, новые флаги, убрать `--rare-circ`, отдельный профиль, уточнить фразу про публичные эндпоинты.
- [ ] Полный прогон тестов и запуск настоящего окна.
