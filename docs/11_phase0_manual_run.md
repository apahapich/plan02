# 11. Ручной запуск Фазы 0

Это руководство описывает, как поднять бота локально и убедиться, что базовый
flow `/start` работает корректно. Никакого реального Telegram API в тестах нет —
здесь речь о живом боте с реальной PostgreSQL.

---

## Что уже можно проверить

- Бот запускается в polling-режиме без traceback.
- Команда `/start` отвечает приветственным сообщением.
- В тексте ответа отображается inline-меню.
- При первом `/start` создаётся строка в таблице `users`.
- При первом `/start` создаётся строка в таблице `wallets`.
- Повторный `/start` не создаёт дублей в `users` и `wallets`.

---

## Что пока НЕ работает

- Кнопки меню (`Создать сделку`, `Мой профиль` и т. д.) нажимаются, но
  callback-обработчиков нет — ответа от бота не будет. Это ожидаемо.
- Сделки не реализованы (Фаза 1).
- Репутация не реализована (Фаза 3).
- Поддержка не реализована (Фаза 5).
- Webhook не реализован — только polling (`TG_USE_WEBHOOK=false`).
- Redis rate limits пока не подключены.
- Реальные платежи через CryptoBot не реализованы (Фаза 2).

---

## Требования перед запуском

| Компонент | Версия |
|---|---|
| Python | **3.12 (рекомендован)**; 3.14 может работать для smoke-test, но prod/Docker ориентирован на 3.12 |
| PostgreSQL | 15+ |
| Redis | 7+ (достаточно пустого экземпляра) |
| poetry | любая актуальная (опционально — есть альтернатива через venv + pip) |

Также нужны:
- Telegram Bot Token, полученный через [@BotFather](https://t.me/BotFather).
- Файл `.env`, заполненный на основе `.env.example`.
- Применённые миграции Alembic.

---

## Минимальный .env для dev

Скопируй `.env.example` в `.env` и заполни как минимум эти переменные:

```dotenv
# Telegram
TG_BOT_TOKEN=123456:AAA-yourBotTokenHere
TG_USE_WEBHOOK=false

# PostgreSQL
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=garant
POSTGRES_PASSWORD=changeme-strong-password
POSTGRES_DB=garant

# Redis (нужен для старта, даже если rate-limits не активны)
REDIS_PASSWORD=changeme-redis-password

# Логирование
LOG_LEVEL=INFO
LOG_FORMAT=text
```

> **Важно:** никогда не коммить `.env` с реальными токенами.
> В `.gitignore` он уже исключён.

---

## Команды запуска

### 1. Установить зависимости

```bash
poetry install
```

### Вариант без Poetry: venv + pip

Используй этот путь, если Poetry зависает, недоступен или конфликтует с окружением.
Python 3.12 рекомендован; 3.14 работает для smoke-test.

**Windows PowerShell:**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install `
  "aiogram>=3.28,<4" `
  "sqlalchemy[asyncio]>=2.0,<2.1" `
  asyncpg alembic redis `
  "pydantic>=2.0" pydantic-settings `
  "apscheduler>=3.10" httpx loguru sentry-sdk
```

**Linux / macOS:**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install \
  "aiogram>=3.28,<4" \
  "sqlalchemy[asyncio]>=2.0,<2.1" \
  asyncpg alembic redis \
  "pydantic>=2.0" pydantic-settings \
  "apscheduler>=3.10" httpx loguru sentry-sdk
```

Для запуска тестов дополнительно установи dev-зависимости:

```bash
python -m pip install \
  pytest pytest-asyncio pytest-cov \
  ruff mypy factory-boy aiosqlite "testcontainers[postgres]"
```

После активации venv остальные команды (`alembic`, `python -m src.bot.main`) запускаются
без префикса `poetry run`:

```bash
python -m alembic upgrade head
python -m src.bot.main
```

### 2. Поднять PostgreSQL и Redis (если не запущены)

```bash
docker compose up -d postgres redis
```

> **Важно:** поднимаем только сервисы `postgres` и `redis`, а не весь
> `docker-compose.yml`. Сервис `bot` в compose запускать **не нужно** —
> иначе получится два конкурирующих polling-процесса. Бот запускается
> локально на следующем шаге.

### 3. Применить миграции

```bash
poetry run alembic upgrade head
```

Ожидаемый вывод:
```
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_users_wallets
```

### 4. Запустить бота

```bash
poetry run python -m src.bot.main
```

Если `poetry` не настроен в PATH или вы используете другой менеджер окружений:

```bash
python -m src.bot.main
# или
python3 -m src.bot.main
```

Ожидаемый вывод при успешном старте:
```
INFO  | Starting bot in polling mode
```

Бот готов к работе. Остановить — `Ctrl+C`.

---

## Ручной чеклист в Telegram

1. Открыть бота по его username в Telegram.
2. Отправить команду `/start`.
3. Проверить текст ответа — должно быть:
   - `Добро пожаловать!`
   - `Текущая комиссия сервиса: 3%`
   - `Ваш ID:` и числовой Telegram ID
   - `⚡ Быстрое меню`
4. Проверить кнопки inline-клавиатуры:
   - `📄 Создать сделку · комиссия 3%` (первая строка, на всю ширину)
   - `👤 Мой профиль` и `⭐ Репутация` (вторая строка, два столбца)
   - `🆘 Поддержка` (третья строка)
   - `📎 Дополнительно` и `👑 Наши проекты` (четвёртая строка, два столбца)
5. Нажать любую кнопку — ответа пока не будет. Это **ожидаемое поведение** на Фазе 0.
6. Отправить `/start` ещё раз и убедиться, что бот снова отвечает (без ошибок).

---

## Проверка БД

Подключись к PostgreSQL (например, через `psql` или любой GUI) и выполни:

```sql
-- Проверить, что пользователь создан
SELECT id, username, first_name, is_premium, registered_at
FROM users
ORDER BY registered_at DESC
LIMIT 5;

-- Проверить, что кошелёк создан
SELECT user_id, balance_usdt, frozen_usdt, created_at
FROM wallets
ORDER BY created_at DESC
LIMIT 5;
```

После первого `/start` в обеих таблицах должна появиться ровно одна строка с
вашим Telegram ID. После повторного `/start` количество строк не изменится.

---

## Типовые проблемы

| Симптом | Причина | Решение |
|---|---|---|
| `ValidationError: tg_bot_token` | Не задан `TG_BOT_TOKEN` в `.env` | Заполни `.env` |
| `asyncpg.exceptions.ConnectionRefusedError` | PostgreSQL не запущен | `docker compose up -d postgres redis` |
| `asyncpg.exceptions.InvalidPasswordError` | Неверный `POSTGRES_PASSWORD` | Проверь `.env` |
| `alembic.util.exc.CommandError: Can't locate revision` | Миграции не применены | `alembic upgrade head` |
| `NotImplementedError: Webhook mode` | `TG_USE_WEBHOOK=true` в `.env` | Установи `TG_USE_WEBHOOK=false` |
| Кнопки не отвечают | Callback-обработчики не реализованы | Это нормально на Фазе 0 |
| `ModuleNotFoundError` | Зависимости не установлены | `poetry install` или venv + pip (см. выше) |

---

## Когда считать ручной smoke-test успешным

- [x] Бот запустился без traceback в консоли.
- [x] `/start` получает ответ с приветственным текстом и inline-клавиатурой.
- [x] В `users` появилась строка с вашим Telegram ID.
- [x] В `wallets` появилась строка с вашим Telegram ID.
- [x] Повторный `/start` не добавляет новых строк в `users` и `wallets`.
- [x] Все шесть кнопок inline-меню видны.

После прохождения всех пунктов Фаза 0 считается проверенной вручную.
