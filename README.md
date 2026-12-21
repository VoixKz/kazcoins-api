# kazcoins.nationalbank.kz — reverse-engineered API

Неофициальный разбор закрытых (недокументированных) JSON-эндпоинтов, которые использует
фронтенд магазина НБК (`kazcoins.nationalbank.kz`, Next.js + axios).

> Это не API самого Национального Банка — это внутренний API его магазина.
> Точка входа: `https://api-kazcoins.nationalbank.kz`

---

## Важно перед чтением

1. **Авторизация — через ЭЦП/биометрию (eGov).** Пароль по email/телефону не используется.
   Регистрация/вход идут через `/api/get-auth-xml`, `/api/sign-register`, `/api/verify-auth-sign-login`
   и `/api/biometric/auth/login`. Обычным HTTP-клиентом без ЭЦП авторизоваться невозможно.
2. **Каждая запись в корзину требует reCAPTCHA v3** (`recaptcha_version: 3`, `recaptcha_token`)
   с action `add_to_cart`. При «подозрительной активности» сервер отвечает `403` и фронтенд
   показывает reCAPTCHA v2. Обход капчи **не поддерживается** — это нарушение правил сайта.
3. **Магазин работает по расписанию:** `/api/working-hours` → `status`, `start_time`, `close_time`
   (сейчас `10:00–13:00`, зона Asia/Almaty). Вне окна API отдаёт `{"message":"Shop is closed"}`.
4. **Корзина резервируется на 15 минут** (`reserved_at + 15min`, зона `Asia/Almaty`).
5. Текущее состояние (ноябрь 2026) — продажи приостановлены на ремонт филиала в Алматы,
   большинство эндпоинтов ответят `Shop is closed`.

---

## Эндпоинты

### Публичные (без авторизации) — безопасно опрашивать

| Метод | Путь | Назначение |
|-------|------|-----------|
| GET | `/api/working-hours` | Статус магазина и часы работы |
| GET | `/api/cities` | Справочник городов/регионов |
| GET | `/api/series` | Список серий монет |
| GET | `/api/catalogue?page=1&size=50` | Каталог с пагинацией |
| GET | `/api/coin/{id}` | Полная карточка монеты (`data`) |
| GET | `/api/coin/{id}/quantity` | Доступное количество по филиалам |
| GET | `/api/cart/v2/calculate/order/limit/{id}` | Лимит на человека (`data.limit`) |
| GET | `/api/news/years` | Список годов новостей |

### Авторизованные (нужна сессия + reCAPTCHA v3)

| Метод | Путь | Тело / примечание |
|-------|------|-------------------|
| GET | `/api/cart/v2` | Текущая корзина (`data[]` с полями `cart`, `carts`, `reserved_at`) |
| GET | `/api/cart/v2/count` | Кол-во позиций |
| GET | `/api/cart/v2/available/up` | Проверка доступности |
| POST | `/api/cart/add/{coin_id}` | `{ coin_id, branches: [{branch_id, count}], recaptcha_version: 3, recaptcha_token }` |
| POST | `/api/cart/v2/available/up` | `{ branch_id, coin_id, current_count, count }` |
| DEL | `/api/cart/v2/remove/{cartId}` | Удалить позицию |
| POST | `/api/order/{orderId}/payment` | Создать оплату |
| GET | `/api/my/orders` | Мои заказы |
| GET | `/api/my/order/{id}/download` | Скачать документ (blob) |
| POST | `/api/orders/cancel` | `{ order_id }` |
| DEL | `/api/orders/{id}/delete_date` | Удалить дату резерва |

### Авторизация (ЭЦП / биометрия)

| Метод | Путь | Примечание |
|-------|------|-----------|
| POST | `/api/get-auth-xml` | XML-челлендж для подписи |
| POST | `/api/sign-register` | `{ ...data, password, password_confirmation }` |
| POST | `/api/verify-auth-sign-login` | Проверка подписи |
| POST | `/api/auth-user` | Профиль (`data`) |
| PUT | `/api/auth-user/address` | Адрес доставки |
| POST | `/api/register/check/unique` | Уникальность email/ИИН |
| POST | `/api/biometric/auth/login` | Вход через биометрию |
| POST | `/api/email/reset`, `/api/password/update` | Сброс пароля/почты |

---

## Форматы данных

### Каталог
```json
{
  "content": [
    {
      "id": 742,
      "name": "AQYQ (Carnelian)",
      "series": { "id": 41, "name_": "MAGIC SYMBOLS" },
      "is_active": 1,
      "is_sale_mobile_app_only": 0,
      "price": 41000,
      "prod_date": "2026-10-22",
      "circulation": 5000,
      "quantity": 0
    }
  ],
  "pagination": { "totalElements": 45, "totalPages": 1, "page": 1, "size": 50 }
}
```

### Карточка монеты (`/api/coin/{id}` → `.data`)
Доп. поля: `description`, `avers_image`, `revers_image`, `metal`, `nominal`, `diameter`,
`weight`, `mass`, `quality`, `type`, `material_type`, `branch_quantity[]`, `similar[]`.

### `/api/working-hours`
```json
{"message":"Success","data":{"status":false,"start_time":"10:00:00","close_time":"13:00:00","text":"<p>...</p>"}}
```

### `/api/cities`
```json
{"message":"Success","data":[{"id":1,"name":"Astana","country":{"id":1,"name":"Kazakhstan"},"zone_id":2}]}
```

---

## Что можно делать легально

- **Мониторинг появления/наличия монеты** — опрос публичных эндпоинтов (без авторизации).
- **Уведомления** в Telegram/консоль при изменении `quantity` > 0.
- **Предзаполнение браузера** — открыть страницу монеты, остальное делает пользователь (капча видна честно).

## Что делать НЕ будем

- Обходить reCAPTCHA (v2/v3) или ЭЦП — это нарушение правил магазина и законодательства.
- Спамить `POST /api/cart/add` без реального токена (сервер всё равно отвечает `403`/`500`).
- Автоматически отправлять биометрический логин.

---

## Быстрый старт (будущий Rust-клиент)

В каталоге `rust-client/` лежит пример на `reqwest + tokio + serde_json + clap`,
но в вашей системе нет Rust — установите через `rustup`, затем:

```bash
cd rust-client
cargo run -- monitor --coin AQYQ --interval 500
cargo run -- list
cargo run -- watch --id 742
```

Флаг `--no-notify` отключает Telegram. Переменные окружения:
`KC_TELEGRAM_TOKEN`, `KC_TELEGRAM_CHAT`.

Файл `rust-client/src/api.rs` — тонкая обёртка над публичными эндпоинтами.
Никаких хуков для капчи или ЭЦП там нет.
