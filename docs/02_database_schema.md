# 02. Схема БД

База — **PostgreSQL 15+**. ORM — SQLAlchemy 2.0 (async, типизированный API через `Mapped[...]`). Миграции — Alembic.

## Принципы

- **Все ID юзеров** — `BIGINT` (Telegram user_id).
- **Денежные суммы** — `NUMERIC(20, 8)`.
- **Время** — `TIMESTAMP WITH TIME ZONE`, всегда UTC.
- **Soft-delete** для всего юридически значимого: `is_deleted BOOL`, `deleted_at TIMESTAMPTZ NULL`, `deleted_by_id BIGINT NULL FK users.id`.
- **Базовые поля везде**: `created_at`, `updated_at` (autoupdate через `onupdate=func.now()`).

## Таблицы

### `users`
Telegram-пользователи. Создаётся автоматически через middleware при первом контакте.

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGINT PK | Telegram user_id |
| `username` | TEXT NULL | @username, может меняться, может отсутствовать |
| `first_name` | TEXT NULL | |
| `last_name` | TEXT NULL | |
| `language_code` | TEXT NULL | IETF код, для будущей локализации |
| `is_premium` | BOOL DEFAULT FALSE | Premium-юзер TG |
| `is_banned` | BOOL DEFAULT FALSE | Забанен в нашем сервисе |
| `banned_at` | TIMESTAMPTZ NULL | |
| `banned_by_id` | BIGINT NULL FK users.id | Кто забанил |
| `ban_reason` | TEXT NULL | |
| `subscription_until` | TIMESTAMPTZ NULL | До какой даты активна подписка |
| `profile_views_count` | INT DEFAULT 0 | Сколько раз смотрели через /и |
| `referrer_id` | BIGINT NULL FK users.id | Кто пригласил |
| `registered_at` | TIMESTAMPTZ DEFAULT now() | |
| `last_seen_at` | TIMESTAMPTZ DEFAULT now() | |

**Индексы:** `username` (для `/и @user`), `referrer_id`, `(is_banned, last_seen_at)`.

---

### `wallets`
Баланс пользователя в боте.

| Поле | Тип | Описание |
|---|---|---|
| `user_id` | BIGINT PK FK users.id | |
| `balance_usdt` | NUMERIC(20, 8) DEFAULT 0 | Доступно к использованию |
| `frozen_usdt` | NUMERIC(20, 8) DEFAULT 0 | Заморожено в активных сделках (для будущего реального эскроу) |
| `total_deposited_usdt` | NUMERIC(20, 8) DEFAULT 0 | Лайфтайм пополнения |
| `total_withdrawn_usdt` | NUMERIC(20, 8) DEFAULT 0 | Лайфтайм выводы |
| `created_at` | TIMESTAMPTZ | |
| `updated_at` | TIMESTAMPTZ | |

**Constraints:** `balance_usdt >= 0`, `frozen_usdt >= 0`.

---

### `deals`
Сделки между пользователями.

| Поле | Тип | Описание |
|---|---|---|
| `id` | UUID PK DEFAULT gen_random_uuid() | |
| `creator_id` | BIGINT FK users.id NOT NULL | Кто создал |
| `partner_id` | BIGINT FK users.id NULL | Кто вступил (NULL пока не вошёл) |
| `creator_role` | ENUM('buyer','seller') NOT NULL | Роль создателя |
| `amount_usdt` | NUMERIC(20, 8) NOT NULL CHECK > 0 | Сумма сделки |
| `commission_pct` | NUMERIC(5, 2) NOT NULL DEFAULT 3.00 | Комиссия сервиса (фиксируется на момент создания) |
| `creator_commission_share` | NUMERIC(5, 2) NOT NULL | Сколько % от комиссии платит создатель (0/25/50/75/100) |
| `terms` | TEXT NOT NULL | Условия сделки |
| `status` | ENUM(*см.ниже*) NOT NULL DEFAULT 'pending_partner' | |
| `deeplink_token` | TEXT UNIQUE NOT NULL | Для `/start dd49eb...` |
| `expires_at` | TIMESTAMPTZ NOT NULL | Когда автоотмена (=created_at + 15 min) |
| `accepted_at` | TIMESTAMPTZ NULL | |
| `completed_at` | TIMESTAMPTZ NULL | |
| `cancelled_at` | TIMESTAMPTZ NULL | |
| `cancellation_reason` | TEXT NULL | |
| `is_deleted` | BOOL DEFAULT FALSE | |
| `deleted_at` | TIMESTAMPTZ NULL | |
| `deleted_by_id` | BIGINT NULL FK users.id | |
| `created_at` | TIMESTAMPTZ | |
| `updated_at` | TIMESTAMPTZ | |

**Статусы сделки (`deal_status` ENUM):**
- `draft` — создаётся в визарде, ещё не финализирована (хранится не в БД, а в Redis FSM; но статус оставлен на будущее)
- `pending_partner` — финализирована, ждём входа партнёра
- `accepted` — партнёр вошёл и подтвердил
- `in_progress` — обе стороны подтвердили выполнение обязательств с одной из сторон (например, оплата получена)
- `completed` — успешно завершена, деньги переведены
- `disputed` — открыт спор, идёт арбитраж
- `cancelled` — отменена кем-то из сторон или арбитром
- `expired` — истёк таймер ожидания партнёра

**Индексы:**
- `(creator_id, status)`
- `(partner_id, status)`
- `deeplink_token` UNIQUE
- `(status, expires_at)` — для шедулера
- `created_at DESC` — для админки

---

### `deal_events`
Лог всех изменений сделки. История.

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `deal_id` | UUID FK deals.id NOT NULL | |
| `actor_id` | BIGINT FK users.id NULL | Кто инициатор (NULL = система) |
| `event_type` | TEXT NOT NULL | created / partner_joined / accepted / disputed / resolved / completed / cancelled |
| `payload` | JSONB | Доп. данные (старый и новый статус и т.д.) |
| `created_at` | TIMESTAMPTZ | |

**Индекс:** `(deal_id, created_at)`.

---

### `reputation_entries`
Отдельные записи репутации (`+реп` / `-реп`).

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `from_user_id` | BIGINT FK users.id NOT NULL | Кто оставил |
| `to_user_id` | BIGINT FK users.id NOT NULL | Кому оставил |
| `type` | ENUM('positive','negative') NOT NULL | |
| `amount_usd` | NUMERIC(20, 2) NULL | Сумма сделки если указана |
| `comment` | TEXT NULL | Текст из сообщения (без команды и упоминания) |
| `source_chat_id` | BIGINT NOT NULL | ID чата-маркетплейса |
| `source_message_id` | BIGINT NOT NULL | ID исходного сообщения |
| `media_type` | ENUM('photo','video','document','none') DEFAULT 'none' | |
| `media_file_id` | TEXT NULL | TG file_id скрина/видео |
| `is_deleted` | BOOL DEFAULT FALSE | |
| `deleted_at` | TIMESTAMPTZ NULL | |
| `deleted_by_id` | BIGINT NULL FK users.id | Кто удалил (админ) |
| `deletion_reason` | TEXT NULL | |
| `created_at` | TIMESTAMPTZ | |

**Constraints:**
- UNIQUE `(from_user_id, source_chat_id, source_message_id)` — нельзя дважды засчитать одно сообщение.
- `from_user_id != to_user_id` (нельзя репить самого себя).

**Индексы:**
- `(to_user_id, is_deleted, type)` — для подсчёта.
- `(from_user_id, created_at DESC)` — антифрод.

---

### `reputation_stats`
Денормализованный кеш статистики репутации (быстрое чтение для `/и`).

| Поле | Тип | Описание |
|---|---|---|
| `user_id` | BIGINT PK FK users.id | |
| `positive_count` | INT DEFAULT 0 | |
| `negative_count` | INT DEFAULT 0 | |
| `total_positive_usd` | NUMERIC(20, 2) DEFAULT 0 | |
| `total_negative_usd` | NUMERIC(20, 2) DEFAULT 0 | |
| `last_reputation_at` | TIMESTAMPTZ NULL | |
| `last_reputation_type` | ENUM('positive','negative') NULL | |
| `updated_at` | TIMESTAMPTZ | |

Обновляется триггером или на стороне приложения в той же транзакции, что и `reputation_entries`. Решение — см. `docs/adr/0002-reputation-stats-update.md` (создадим позже).

---

### `arbitrations`
Споры по сделкам.

| Поле | Тип | Описание |
|---|---|---|
| `id` | UUID PK | |
| `deal_id` | UUID FK deals.id NOT NULL | |
| `opened_by_id` | BIGINT FK users.id NOT NULL | |
| `reason` | TEXT NOT NULL | Описание причины спора |
| `status` | ENUM('open','assigned','in_review','resolved','cancelled') | |
| `assigned_arbitrator_id` | BIGINT FK users.id NULL | |
| `winner_user_id` | BIGINT FK users.id NULL | Кому досталась победа |
| `resolution_text` | TEXT NULL | Обоснование решения |
| `is_deleted` | BOOL DEFAULT FALSE | |
| `created_at` | TIMESTAMPTZ | |
| `assigned_at` | TIMESTAMPTZ NULL | |
| `resolved_at` | TIMESTAMPTZ NULL | |

**Индекс:** `(status, created_at)`, `(assigned_arbitrator_id, status)`.

---

### `arbitration_messages`
Переписка в рамках арбитража (бот ↔ стороны ↔ арбитр).

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `arbitration_id` | UUID FK | |
| `sender_id` | BIGINT FK users.id | |
| `text` | TEXT NULL | |
| `media_type` | ENUM | |
| `media_file_id` | TEXT NULL | |
| `created_at` | TIMESTAMPTZ | |

---

### `transactions`
Все денежные движения. Append-only (никогда не апдейтим финансовые поля).

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `user_id` | BIGINT FK users.id NOT NULL | |
| `type` | ENUM('deposit','withdraw','deal_in','deal_out','commission','refund','adjustment') | |
| `amount_usdt` | NUMERIC(20, 8) NOT NULL | Положительное = пришло, отрицательное = ушло |
| `balance_after` | NUMERIC(20, 8) NOT NULL | Состояние баланса после операции (для аудита) |
| `related_deal_id` | UUID FK deals.id NULL | |
| `related_arbitration_id` | UUID FK arbitrations.id NULL | |
| `external_id` | TEXT NULL | CryptoBot invoice_id / withdraw_id |
| `status` | ENUM('pending','completed','failed','cancelled') | |
| `meta` | JSONB | Любые доп.данные (например ответ CryptoBot) |
| `created_at` | TIMESTAMPTZ | |
| `completed_at` | TIMESTAMPTZ NULL | |

**Индексы:** `(user_id, created_at DESC)`, `external_id`, `(status, type)`.

---

### `admins`
Роли управления.

| Поле | Тип | Описание |
|---|---|---|
| `user_id` | BIGINT PK FK users.id | |
| `role` | ENUM('super_admin','admin','arbitrator','support') NOT NULL | |
| `permissions` | JSONB DEFAULT '{}' | Доп. права (override роли) |
| `added_by_id` | BIGINT FK users.id NULL | |
| `created_at` | TIMESTAMPTZ | |

Иерархия:
- `super_admin` — всё, включая управление админами.
- `admin` — управление сделками, репутацией, банами.
- `arbitrator` — только арбитражи.
- `support` — только просмотр + ответы в поддержку.

---

### `audit_logs`
Лог всех админских действий. Никогда не удаляется.

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `admin_id` | BIGINT FK users.id NOT NULL | |
| `action` | TEXT NOT NULL | Имя действия (`delete_reputation`, `ban_user`, `resolve_arbitration` ...) |
| `target_type` | TEXT NOT NULL | `user` / `deal` / `reputation` / `arbitration` |
| `target_id` | TEXT NOT NULL | ID объекта (BIGINT → TEXT для универсальности) |
| `payload` | JSONB | Что именно изменилось (до/после) |
| `ip` | INET NULL | На будущее, если будет web |
| `created_at` | TIMESTAMPTZ | |

**Индекс:** `(admin_id, created_at)`, `(target_type, target_id)`.

---

### `bans`
История банов (отдельно от поля в users — чтобы видеть историю).

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `user_id` | BIGINT FK | |
| `banned_by_id` | BIGINT FK | |
| `reason` | TEXT | |
| `banned_at` | TIMESTAMPTZ | |
| `expires_at` | TIMESTAMPTZ NULL | NULL = перманент |
| `lifted_at` | TIMESTAMPTZ NULL | Когда сняли |
| `lifted_by_id` | BIGINT NULL | |

---

### `blacklist_phrases`
Чёрный список фраз/слов для антифрода в репутации и условиях сделок.

| Поле | Тип | Описание |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `pattern` | TEXT | Regex или подстрока |
| `is_regex` | BOOL DEFAULT FALSE | |
| `severity` | ENUM('warn','block') | warn = логируем, block = отказываем |
| `category` | TEXT | drugs / weapons / cp / fraud / other |
| `added_by_id` | BIGINT FK | |
| `created_at` | TIMESTAMPTZ | |

---

### `reputation_chats`
Список чатов, где бот слушает команды репутации.

| Поле | Тип | Описание |
|---|---|---|
| `chat_id` | BIGINT PK | |
| `chat_title` | TEXT | |
| `is_active` | BOOL DEFAULT TRUE | |
| `added_at` | TIMESTAMPTZ | |
| `added_by_id` | BIGINT FK users.id | |

---

## Будущие таблицы (упоминаем, но не реализуем в MVP)

- `referrals` — для реферальной программы (структура есть в `users.referrer_id`, отдельной таблицы пока не делаем).
- `subscriptions` — расширенная подписочная модель (пока только поле в `users`).
- `notifications_queue` — отложенные уведомления.

## Миграции (alembic)

- Первая миграция (`0001_initial.py`) создаёт **все таблицы выше**.
- Каждое изменение схемы — новая миграция.
- Запрет: ломающие миграции на проде. Только additive (добавить столбец с default) или с явным downtime-планом.
- Включаем `compare_type=True` и `compare_server_default=True` в `env.py`.

## Триггеры и serverside

- `updated_at` обновляется триггером `BEFORE UPDATE` (готовая функция `update_updated_at_column()`).
- `gen_random_uuid()` доступен через `CREATE EXTENSION pgcrypto`.
- На старте миграции — `CREATE EXTENSION IF NOT EXISTS pgcrypto`.

## Бэкапы

- `pg_dump --format=custom` каждый час, ротация 7 дней.
- Один раз в сутки — в S3-совместимое хранилище (например, Backblaze B2 / Cloudflare R2).
- Раз в месяц — проверка восстановления из бэкапа на staging.
