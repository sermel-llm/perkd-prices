# perkd-prices

Трекер цен (модуль `prices`) на товары в интернет-магазинах: сам обходит магазины по расписанию, хранит историю, показывает динамику и пишет в Telegram, когда цена достигла нового минимума или опустилась ниже вашего порога.

Первый модуль [perkd](https://github.com/sermel-llm/perkd) — открытой персональной информационной системы по модели **«один пользователь = один VPS»**: данные хранятся только на вашем сервере.

## Возможности

- Товары по категориям; у каждого товара — несколько ссылок на магазины.
- При добавлении ссылки цена сразу проверяется; источники с ошибкой (капча, блокировка, «цена не найдена») помечены ⚠️ с причиной.
- Обычная цена, цена со скидкой, наличие; регион — по умолчанию магазина (обычно Москва).
- Лучшая цена «по рынку» и график дневного минимума с подписью магазина.
- Порог уведомления в рублях или в % от цены при добавлении.
- Telegram: 🔥 новый исторический минимум (сразу, с учётом тихих часов), ежедневная сводка, сообщения о сломанных источниках; ничего не теряется и не дублируется.
- Защита от ошибок разбора: скачок цены больше 40 % за проверку не учитывается, пока не подтвердится.
- Вход по паролю, ограничение попыток; ночные резервные копии с шифрованием и отправкой в приватный git-репозиторий.
- Экспорт и импорт списка товаров в TOML.
- Запасной вариант на Claude: если парсер не нашёл цену на странице, её читает Claude под вашим аккаунтом (с дневным лимитом вызовов).

Сайты с защитой от ботов (например, dns-shop.ru, onlinetrade.ru) не поддерживаются: трекер не запускает браузер.

## Установка

Нужен VPS с Docker и Compose, домен (или поддомен) и бот Telegram.

### Вместе с perkd (рекомендуется)

1. Установите инфраструктуру [perkd](https://github.com/sermel-llm/perkd): Caddy получит HTTPS-сертификат для вашего поддомена (`PRICES_DOMAIN`).
2. Склонируйте трекер и заполните настройки:
   ```bash
   git clone https://github.com/sermel-llm/perkd-prices.git && cd perkd-prices
   git checkout v1.1.0
   cp .env.example .env
   ```
3. Пароль и секрет сессии (вывод вставьте в `.env` целиком):
   ```bash
   docker compose build
   docker compose run --rm --entrypoint tracker app hash-password
   docker compose run --rm --entrypoint tracker app secret-key
   ```
4. В `.env` поставьте `TRACKER_ENV=prod`, впишите токен бота и chat id (бота создаёт @BotFather; chat id — например, через @userinfobot).
   Для запасного разбора через Claude выполните `claude setup-token` на компьютере, где вы вошли в Claude Code, и впишите токен в `CLAUDE_CODE_OAUTH_TOKEN` (без него трекер работает только парсерами).
5. Запуск: `docker compose up -d`. Откройте `https://<ваш поддомен>`, войдите и добавьте товары (или импортируйте TOML на странице «Настройки»).

Проверить связь с Telegram: «Настройки» → «Отправить тестовое сообщение».

### Настройки (`.env`)

| Переменная | Что это |
|---|---|
| `TRACKER_ENV` | `prod` на сервере; `dev` — разработка (сообщения помечаются `[dev]`, без пароля интерфейс открыт) |
| `TRACKER_TIMEZONE` | часовой пояс расписания и отображения времени (по умолчанию `Europe/Moscow`) |
| `TRACKER_AUTH` | `internal` — свой пароль; `proxy` — вход обеспечивает общий прокси perkd |
| `TRACKER_PASSWORD_HASH`, `TRACKER_SECRET_KEY` | хэш пароля и секрет cookie (команды выше) |
| `TRACKER_TELEGRAM_BOT_TOKEN`, `TRACKER_TELEGRAM_CHAT_ID` | бот и чат для уведомлений |
| `TRACKER_BACKUP_AGE_RECIPIENT` | публичный ключ [age](https://age-encryption.org) для шифрования копий |
| `TRACKER_LLM`, `TRACKER_LLM_MODEL` | `claude-cli` — запасной разбор через Claude (модель по умолчанию `haiku`); `off` — выключить |
| `CLAUDE_CODE_OAUTH_TOKEN` | токен входа в ваш аккаунт Claude (`claude setup-token`) |
| `TRACKER_BACKUP_GIT_REMOTE`, `TRACKER_BACKUP_SSH_KEY` | приватный репозиторий для копий и ключ доступа к нему |

Расписание обходов и сводок, тихие часы и содержание сводки меняются в интерфейсе («Настройки»).

## Обновление и откат

Каждая версия — тег `vX.Y.Z` (см. [CHANGELOG](CHANGELOG.md)).

```bash
git fetch --tags && git checkout vX.Y.Z
docker compose up -d --build
```

При каждом запуске контейнер сохраняет копию базы в `data/backups/pre-start-*.db` и только потом применяет миграции.

Откат на прежнюю версию:

```bash
docker compose down
git checkout v<прежняя>
cp data/backups/pre-start-<время перед обновлением>.db data/tracker.db
docker compose up -d --build
```

## Резервные копии

- Каждую ночь в 03:30 — копия базы в `data/backups/tracker-*.db.age` (хранятся 14 последних) и, если задан `TRACKER_BACKUP_GIT_REMOTE`, в приватный git-репозиторий. Без ключа шифрования копии не отправляются никуда.
- Ключ: `age-keygen -o backup-key.txt`; строку `# public key: age1…` впишите в `TRACKER_BACKUP_AGE_RECIPIENT`, а сам `backup-key.txt` храните **не на сервере** (менеджер паролей).
- Для git: создайте приватный репозиторий, ключ `ssh-keygen -t ed25519 -f data/.ssh/backup_key -N ""` и добавьте `backup_key.pub` в Deploy keys репозитория с правом записи.

Восстановление:

```bash
age -d -i backup-key.txt tracker-20261201-033000.db.age > tracker.db
docker compose down && cp tracker.db data/tracker.db && docker compose up -d
```

## Разработка

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn tracker.app:app --reload
ruff check . && ruff format --check . && pytest -q
```

Новый магазин: если универсальный разбор (JSON-LD, microdata, meta) не справляется, добавьте парсер в `tracker/parsers/sites/` и сохранённую страницу в `tests/fixtures/`.

## Лицензия

[GNU AGPL-3.0](LICENSE): пользоваться, изменять и распространять можно свободно; изменённую версию, доступную другим людям по сети, нужно публиковать с исходным кодом.
