# 01. Архитектура

## Высокоуровневая диаграмма

```
┌──────────────────────────────────────────────────────────────────┐
│                       Telegram (Bot API)                          │
└────────────────────────────┬─────────────────────────────────────┘
                             │ webhook (prod) / polling (dev)
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│                  aiogram 3.x Dispatcher                           │
│  ┌────────────────────────────────────────────────────────────┐  │
│  │  Middlewares: ThrottleMiddleware → UserRegisterMiddleware  │  │
│  │                → BanCheckMiddleware → I18nMiddleware       │  │
│  └─────────────────────────┬──────────────────────────────────┘  │
│                            ▼                                      │
│  ┌────────────────────────────────────────────────────────────┐  │
│  │  Routers:                                                   │  │
│  │   • private/  (личные сообщения с ботом)                   │  │
│  │   • group/    (групповой чат: +реп, /и)                    │  │
│  │   • admin/    (админские команды)                          │  │
│  └─────────────────────────┬──────────────────────────────────┘  │
│                            ▼                                      │
│  ┌────────────────────────────────────────────────────────────┐  │
│  │  Handlers (тонкие)                                         │  │
│  │   - парсит update                                          │  │
│  │   - валидирует через pydantic                              │  │
│  │   - вызывает service                                       │  │
│  │   - форматирует ответ из texts/                            │  │
│  └─────────────────────────┬──────────────────────────────────┘  │
└────────────────────────────┼─────────────────────────────────────┘
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│              Services (бизнес-логика, не знают про aiogram)       │
│   DealService · ReputationService · WalletService                │
│   ArbitrationService · UserService · AdminService                │
└────────────────────────────┬─────────────────────────────────────┘
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│         Repositories (доступ к БД, единственный путь)             │
│   UserRepository · DealRepository · ReputationRepository ...      │
└────────────────────────────┬─────────────────────────────────────┘
                             ▼
                  ┌──────────────────────┐
                  │  PostgreSQL (async)  │
                  │   + Alembic          │
                  └──────────────────────┘

       Параллельно в системе:
       ┌──────────────────┐  ┌─────────────────────┐  ┌──────────────┐
       │ Redis            │  │ APScheduler         │  │ CryptoBot    │
       │ - FSM storage    │  │ - deal timeout 15m  │  │ - invoices   │
       │ - rate limits    │  │ - reminders         │  │ - payouts    │
       │ - reputation     │  │ - cleanup expired   │  │ - webhooks   │
       │   counters cache │  └─────────────────────┘  └──────────────┘
       └──────────────────┘
```

## Слои и их обязанности

### 1. Handlers (`src/bot/handlers/`)
**Цель:** связать Telegram-апдейт с бизнес-логикой.

**Что делают:**
- Принимают `Message` / `CallbackQuery` от aiogram.
- Парсят данные из апдейта.
- Валидируют через pydantic-схему (`src/bot/schemas/`).
- Вызывают **один** метод сервиса.
- Берут текст ответа из `src/bot/texts/`.
- Формируют клавиатуру из `src/bot/keyboards/`.
- Отправляют ответ.

**Чего НЕ делают:**
- Не пишут в БД напрямую.
- Не рассчитывают комиссии, балансы, статусы.
- Не вызывают другие хендлеры.
- Не содержат `if/else` бизнес-правил (тип "если баланс > X и юзер VIP, то...").

**Размер:** хороший хендлер — 10-30 строк.

### 2. Services (`src/core/services/`)
**Цель:** реализовать бизнес-логику без привязки к транспорту.

**Что делают:**
- Принимают чистые данные / DTO (pydantic-модели).
- Вызывают репозитории для чтения/записи.
- Реализуют правила: расчёт комиссии, проверка прав, переходы статусов, антифрод.
- Возвращают результат / выбрасывают доменные исключения (`src/core/exceptions.py`).
- Логируют значимые события через `loguru`.

**Чего НЕ делают:**
- Не знают про `Message`, `Bot`, `CallbackQuery`.
- Не форматируют тексты для пользователя.
- Не пишут SQL.

### 3. Repositories (`src/core/repositories/`)
**Цель:** инкапсулировать доступ к БД.

**Что делают:**
- Принимают `AsyncSession` через DI (или работают через свой).
- Имеют CRUD-методы: `get_by_id`, `create`, `update`, `delete` (soft где надо), `list_by_filter`.
- Используют `selectinload` / `joinedload` для избежания N+1.

**Чего НЕ делают:**
- Не содержат бизнес-логики.
- Не зависят от aiogram.

### 4. Models (`src/core/models/`)
SQLAlchemy 2.0 ORM модели с `DeclarativeBase` и type-annotated columns. Никакой логики, только структура данных + базовые свойства.

### 5. DB (`src/db/`)
- `base.py` — `DeclarativeBase`.
- `session.py` — `async_engine`, `async_sessionmaker`, dependency для middleware.

## Поток типичного запроса (пример: создание сделки)

```
1. User жмёт «Создать сделку» в боте
2. CallbackQuery → ThrottleMiddleware (есть лимит? → пропускает)
                → UserRegisterMiddleware (создаёт/обновляет users.last_seen_at)
                → BanCheckMiddleware (не забанен? → пропускает)
3. private/deal_wizard.py::handle_create_deal_start
   - устанавливает FSM state DealCreation.waiting_role
   - вызывает DealService.start_creation(user_id) (создаёт draft в Redis)
   - отвечает текстом из texts/ru.py + клавиатура roles_keyboard()
4. User жмёт «Покупатель»
5. CallbackQuery → handle_role_selected
   - читает FSM state, валидирует выбор
   - DealService.set_role(draft_id, role=Buyer)
   - переход FSM → DealCreation.waiting_amount
   - отвечает шагом 2/6
... и так до шага 6/6
6. На шаге 6 → DealService.finalize_creation(draft_id)
   - открывает транзакцию БД
   - создаёт запись в deals со статусом pending
   - генерирует deeplink_token (UUID)
   - планирует APScheduler job через 15 минут на отмену
   - коммитит транзакцию
   - возвращает deal_id и token
7. Handler формирует deeplink и отправляет пользователю
```

## Паттерны

### Repository pattern
Базовый класс `BaseRepository[Model]` с типовыми CRUD-методами. Конкретные репозитории наследуются и добавляют доменные методы.

```python
class UserRepository(BaseRepository[User]):
    async def get_by_username(self, username: str) -> User | None: ...
    async def increment_profile_views(self, user_id: int) -> None: ...
```

### Service layer
Сервисы — stateless классы или модули, принимают зависимости через конструктор:

```python
class DealService:
    def __init__(
        self,
        deal_repo: DealRepository,
        user_repo: UserRepository,
        wallet_service: WalletService,
        scheduler: AsyncIOScheduler,
    ): ...
```

### DI через aiogram middleware
В `aiogram` зависимости пробрасываются через `data` middleware. Создаём `DependencyMiddleware`, который кладёт `session`, `repos`, `services` в `data` каждого хендлера.

### Pydantic для всех границ
- Входящие данные от юзера (введённая сумма, текст условий) — валидируются pydantic-схемами.
- Конфиг — `pydantic-settings`.
- DTO между слоями — pydantic-модели.

### Soft-delete
Базовый миксин `SoftDeleteMixin` с полями `is_deleted: bool = False`, `deleted_at`, `deleted_by_id`. Базовый репозиторий по умолчанию фильтрует `is_deleted=False`, есть отдельный метод `list_including_deleted` для админки.

### Audit log
Декоратор `@audit("action_name")` на админских методах сервиса, который автоматически пишет в `audit_logs`. Альтернатива — явный вызов `await audit_service.log(...)`.

## Конфигурация (`src/bot/config.py`)

`pydantic-settings` читает `.env`. Settings — синглтон через `lru_cache`.

Группы переменных:
- **TG_BOT_TOKEN, TG_WEBHOOK_URL, TG_WEBHOOK_SECRET** — токены и вебхук.
- **DB_URL** — `postgresql+asyncpg://...`.
- **REDIS_URL** — `redis://...`.
- **CRYPTOBOT_API_TOKEN, CRYPTOBOT_BASE_URL** — платежи.
- **ADMIN_IDS** — список TG ID супер-админов (стартовая загрузка).
- **REPUTATION_CHAT_IDS** — список чат-ID, где работает система репутации.
- **SENTRY_DSN, LOG_LEVEL** — наблюдаемость.
- **DEAL_TIMEOUT_MINUTES = 15** — настройки таймаутов.
- **COMMISSION_PCT = 3** — комиссия сервиса.

## Хранилища

| Что | Где |
|---|---|
| Юзеры, сделки, репутация, транзакции, логи | PostgreSQL |
| FSM-состояния визарда | Redis (TTL = 1 час) |
| Rate limits | Redis |
| Кеш repuation-summary | Redis (TTL = 5 минут, инвалидация при изменении) |
| Скрины/медиа из репутации | file_id в TG (не качаем себе), в БД только id |
| Долгие задачи (планировщик) | APScheduler с jobstore в PostgreSQL |

## Запуск (high-level)

- **Dev:** polling (быстрая итерация). `python -m src.bot.main`.
- **Prod:** webhook через `aiogram.webhook.aiohttp_server`, поднимается отдельным процессом за nginx. Поддержка graceful shutdown по SIGTERM.

## Стратегия отказоустойчивости

- **Идемпотентность:** все хендлеры платежных вебхуков (CryptoBot → нам) идемпотентны (по `invoice_id`).
- **Транзакции:** перевод средств выполняется в одной БД-транзакции с записью в `transactions` (атомарно меняем баланс и логируем).
- **Бэкапы:** pg_dump каждый час, хранятся 7 дней локально + S3-совместимое хранилище раз в сутки.
- **Алёрты:** Sentry на любую необработанную ошибку, отдельный канал в TG для критических событий (упал воркер, не отвечает CryptoBot).
