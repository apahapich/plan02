# 07. Внешние интеграции

## CryptoBot (@CryptoBot / @send)

**Что это:** платёжный сервис Telegram для приёма и отправки криптовалюты, в т.ч. USDT (TON network).
**Документация:** https://help.crypt.bot/crypto-pay-api

### Что используем
- **Create Invoice** — пополнение баланса юзера.
- **Transfer** — выплаты (вывод средств юзера).
- **Webhook** — нотификация о статусе платежа.

### Ключевые поля конфига
```
CRYPTOBOT_API_TOKEN=...        # из @CryptoBot → Crypto Pay
CRYPTOBOT_BASE_URL=https://pay.crypt.bot/api
CRYPTOBOT_WEBHOOK_SECRET=...   # для верификации подписи
CRYPTOBOT_TESTNET=false        # для разработки
```

### Поток пополнения

```
1. User → Кошелёк → Пополнить → вводит сумму
2. WalletService.create_deposit(user_id, amount):
   - вызов POST /createInvoice (asset=USDT, amount, hidden_message=...)
   - сохраняем transactions(type='deposit', status='pending', external_id=invoice_id)
   - возвращаем pay_url
3. Бот шлёт юзеру кнопку "Оплатить" → pay_url (открывает @CryptoBot)
4. Юзер оплатил → CryptoBot шлёт webhook на /webhook/cryptobot
5. CryptoBotWebhookHandler:
   - верифицирует подпись (X-Crypto-Pay-API-Signature)
   - идемпотентно по invoice_id обновляет transactions.status='completed'
   - инкрементит wallets.balance_usdt в одной транзакции
   - уведомляет юзера
```

### Поток вывода

```
1. User → Кошелёк → Вывести → вводит сумму
2. Проверки: balance >= amount, не забанен, KYC не нужен (MVP)
3. WalletService.create_withdrawal(...):
   - в транзакции БД: вычитаем из balance_usdt, создаём transactions(type='withdraw', status='pending')
   - вызов POST /transfer (user_id=tg_id, asset=USDT, amount)
4. CryptoBot отвечает success/fail:
   - success → transactions.status='completed', external_id=transfer_id
   - fail → ROLLBACK + transactions.status='failed' + возврат средств на баланс
```

### Идемпотентность

Все webhook-и от CryptoBot должны быть идемпотентны:
- Перед обновлением: `SELECT ... FOR UPDATE` по `transactions.external_id`.
- Если уже `completed` — игнор, возвращаем 200.

### Защита

- Верификация подписи webhook через HMAC-SHA256 (см. доку CryptoBot).
- Whitelist IP (если CryptoBot публикует).
- Логирование raw payload в БД-таблицу `webhook_logs` (заведём в фазе 2) с TTL 30 дней — для разборов.

---

## Telegram Bot API

- Через aiogram 3.28+.
- Webhook в проде, polling в dev.
- Long polling timeout 30 сек.
- Rate limit на отправку (aiogram сам делает retry, но мы стрелочки на throttling в наших middleware).
- Используем `parse_mode="HTML"` по умолчанию (escape всех user-generated строк через `html.escape`).

---

## Sentry

```
SENTRY_DSN=https://...@sentry.io/...
SENTRY_ENVIRONMENT=production
SENTRY_TRACES_SAMPLE_RATE=0.1
```

Что отправляем:
- Все необработанные исключения.
- Custom-events на критические бизнес-операции (резко упавшая конверсия сделок, всплеск отказов CryptoBot).

Что НЕ отправляем:
- Текст условий сделок (может быть PII).
- Содержимое сообщений из чатов.

---

## Возможные будущие интеграции (упоминание)

- **TON SDK напрямую** — для реального эскроу без CryptoBot.
- **OpenAI/Anthropic API** — для автоматического анализа условий сделки (детект скама).
- **Grafana / Prometheus** — метрики, если разрастёмся.
