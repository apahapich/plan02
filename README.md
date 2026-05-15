# Garant Bot

Telegram-бот автогаранта (эскроу-сервис для сделок в USDT) + система репутации для группового чата-маркетплейса.

## Что внутри

- 🤝 Создание сделок между сторонами (6-шаговый визард).
- 💰 Кошелёк с пополнением и выводом через CryptoBot.
- ⚖️ Арбитраж споров с участием оператора-менеджера.
- ⭐ Система репутации (`+реп / -реп / /и`) в групповых чатах.
- 🛠 Админ-панель в этом же боте (роли: super_admin / admin / arbitrator / support).

## Документация

Вся проектная документация — в `docs/`.

**Старт:**
- `CLAUDE.md` — правила работы для AI-агента, читается перед каждой задачей.
- `docs/00_overview.md` — что и зачем строим.
- `docs/01_architecture.md` — слои, паттерны, зависимости.
- `docs/02_database_schema.md` — все таблицы, поля, индексы.

**Доменные:**
- `docs/03_deal_wizard.md` — пошаговый визард сделки.
- `docs/04_reputation_system.md` — парсер `+реп`, команда `/и`.
- `docs/05_arbitration.md` — споры.
- `docs/06_admin_panel.md` — что может админ.
- `docs/07_api_integrations.md` — CryptoBot, Sentry, прочее.
- `docs/08_security.md` — rate limits, антифрод.
- `docs/09_deployment.md` — Docker, nginx, бэкапы.
- `docs/10_legal.md` — запрещёнка, ToS.

**Архитектурные решения:**
- `docs/adr/0001-tech-stack.md`
- `docs/adr/0002-mvp-escrow-imitation.md`

## Стек

Python 3.12 · aiogram 3.28+ · SQLAlchemy 2.0 (async) · PostgreSQL 15 · Redis 7 · APScheduler · Alembic · Docker.

## Быстрый старт (dev)

```bash
git clone <repo>
cd garant-bot
cp .env.example .env  # заполнить токены
docker compose up -d postgres redis  # only dependencies for local dev
poetry install
poetry run alembic upgrade head
poetry run python -m src.bot.main
```

> Если Poetry зависает или недоступен — используй venv + pip.
> Подробная инструкция: [`docs/11_phase0_manual_run.md`](docs/11_phase0_manual_run.md).

## План разработки (фазы)

Подробно — в `PLAN.md`.

- [ ] **Фаза 0** — фундамент (текущая).
- [ ] **Фаза 1** — визард сделки end-to-end.
- [ ] **Фаза 2** — кошелёк и платежи.
- [ ] **Фаза 3** — репутация.
- [ ] **Фаза 4** — арбитраж.
- [ ] **Фаза 5** — админка.
- [ ] **Фаза 6** — полировка.
- [ ] **Фаза 7** — прод-деплой.

## Phase 0 manual run

Инструкция по ручному запуску и чеклист проверки `/start` — в
[`docs/11_phase0_manual_run.md`](docs/11_phase0_manual_run.md).

## Лицензия

Проприетарная. Все права защищены.
