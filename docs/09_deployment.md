# 09. Деплой

## Окружения

- **dev** — локально или dev-VPS, polling, testnet CryptoBot, тестовый чат репутации.
- **staging** — на отдельном поддомене, webhook, отдельная БД, отдельный бот @YourBotStaging.
- **prod** — основной.

## Стек

- VPS (Ubuntu 24.04 LTS, минимум 2 vCPU / 4 GB RAM для MVP).
- Docker + Docker Compose.
- nginx как reverse-proxy для webhook.
- Let's Encrypt через certbot для TLS.
- PostgreSQL 15 в docker.
- Redis 7 в docker.
- Bot в docker.

## docker-compose.yml (структура)

```yaml
services:
  postgres:
    image: postgres:15-alpine
    restart: unless-stopped
    environment:
      POSTGRES_USER: garant
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: garant
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "garant"]
      interval: 5s
      timeout: 5s
      retries: 5

  redis:
    image: redis:7-alpine
    restart: unless-stopped
    command: redis-server --requirepass ${REDIS_PASSWORD}
    volumes:
      - redisdata:/data
    healthcheck:
      test: ["CMD", "redis-cli", "-a", "${REDIS_PASSWORD}", "ping"]

  bot:
    build: .
    restart: unless-stopped
    env_file: .env
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    ports:
      - "127.0.0.1:8080:8080"   # webhook порт
    command: python -m src.bot.main

  scheduler:
    build: .
    restart: unless-stopped
    env_file: .env
    depends_on:
      - postgres
    command: python -m src.bot.scheduler_worker
    # Альтернатива - запускать APScheduler в том же процессе, что и bot.
    # Решим в фазе 1 после нагрузочного теста.

volumes:
  pgdata:
  redisdata:
```

## Применение миграций

В CI/CD или вручную:
```bash
docker compose run --rm bot alembic upgrade head
```

## nginx (фрагмент)

```nginx
server {
    listen 443 ssl http2;
    server_name bot.example.com;

    ssl_certificate     /etc/letsencrypt/live/bot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.example.com/privkey.pem;

    location /webhook/telegram {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_http_version 1.1;
    }

    location /webhook/cryptobot {
        proxy_pass http://127.0.0.1:8080;
    }
}
```

## Установка webhook

После первого деплоя — `python scripts/set_webhook.py` (создадим в Фазе 1):
```python
await bot.set_webhook(
    url="https://bot.example.com/webhook/telegram",
    secret_token=settings.tg_webhook_secret,
    allowed_updates=["message", "callback_query", "chat_member"],
)
```

## Бэкапы

```bash
# /etc/cron.hourly/pg_backup
docker compose exec -T postgres pg_dump -U garant -Fc garant > /backups/$(date +%F_%H).dump
# ротация: оставить последние 7 * 24 файлов
find /backups -type f -mtime +7 -delete
```

Раз в сутки cron-job заливает свежий дамп в S3-совместимое хранилище (через `rclone` или `aws s3 cp`).

## Мониторинг

- **Healthcheck endpoint** `/healthz` в боте — отдаёт 200 если бот жив и БД ответила.
- **Uptime monitor** (UptimeRobot / BetterStack) — пингует `/healthz` каждую минуту.
- **Sentry** — ошибки и performance.
- **Логи** — JSON-формат, отгружаются в Loki / Grafana / CloudWatch (что есть под рукой).

## Деплой-команды (для людей)

```bash
# первый раз
ssh user@server
git clone <repo> /opt/garant-bot && cd /opt/garant-bot
cp .env.example .env && nano .env  # заполнить
docker compose up -d --build
docker compose run --rm bot alembic upgrade head
docker compose run --rm bot python scripts/seed_admins.py
docker compose run --rm bot python scripts/set_webhook.py

# обновление
cd /opt/garant-bot
git pull
docker compose up -d --build
docker compose run --rm bot alembic upgrade head
# (webhook не сбрасывать)
```

## Откат

- Если миграция плохая: `docker compose run --rm bot alembic downgrade -1`.
- Если код плохой: `git checkout <prev-tag> && docker compose up -d --build`.
- Если БД сломалась: восстановить из бэкапа через `pg_restore`.

## Что мы НЕ делаем в MVP

- Kubernetes (overkill для одного бота).
- Multi-region.
- Blue/green deployment.
- Канареечные релизы.

Эти штуки имеют смысл с >10k активных юзеров.
