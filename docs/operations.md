# Эксплуатация

Все команды — на сервере, в папке трекера (`cd ~/price-tracker`), если не сказано иное.

## Обновление

Каждая версия — тег `vX.Y.Z`; что в ней нового — [CHANGELOG](../CHANGELOG.md).

```bash
git fetch --tags && git checkout vX.Y.Z
docker compose up -d --build
```

При запуске контейнер сам делает копию базы (`data/backups/pre-start-*.db`, хранятся 5 последних) и только потом применяет миграции. Проверка — номер версии в подвале сайта и `docker compose ps` (состояние `healthy`).

Перед обновлением прочитайте раздел версии в CHANGELOG: если там есть новые переменные `.env`, допишите их (образец — `.env.example`).

## Откат

Если новая версия работает плохо — прежний тег и копия базы, сделанная **перед** обновлением:

```bash
docker compose down
git checkout v<прежняя>
ls -1 data/backups/pre-start-*.db          # время в имени — UTC
cp data/backups/pre-start-<время перед обновлением>.db data/tracker.db
docker compose up -d --build
```

Копия возвращает базу к моменту обновления: цены, собранные новой версией, пропадут — это цена надёжности. Откатывать миграции командой alembic не нужно.

## Резервные копии

| Что | Когда | Где | Сколько хранится |
|---|---|---|---|
| `pre-start-*.db` | при каждом запуске контейнера | `data/backups/` | 5 |
| `tracker-*.db.age` | каждую ночь в 03:30 и по кнопке в «Настройках» | `data/backups/` и приватный git-репозиторий | 14 на сервере, в git — вся история |

Копия — это вся база: товары, история цен, настройки и фото товаров (они хранятся в базе, а не отдельными файлами). Ночные копии зашифрованы ключом age; без ключа их не прочитать даже владельцу репозитория. Если копия не получилась, придёт сообщение в Telegram «❌ Резервная копия не сделана».

### Восстановление из ночной копии

На компьютере с ключом `backup-key.txt`:

```bash
git clone git@github.com:<вы>/prices-data.git && cd prices-data
git log --oneline -- tracker.db.age        # выбрать дату; по умолчанию — последняя
age -d -i backup-key.txt tracker.db.age > tracker.db
scp tracker.db user@<сервер>:~/price-tracker/tracker.db.restored
```

На сервере:

```bash
docker compose down
cp data/tracker.db data/tracker.db.before-restore
mv tracker.db.restored data/tracker.db
docker compose up -d
```

Копия за конкретный день: `git checkout <коммит> -- tracker.db.age` перед расшифровкой.

**Раз в несколько месяцев проверяйте восстановление** на другом компьютере: копия, которую ни разу не расшифровали, — не копия.

### Переезд на другой сервер

Установите трекер на новом сервере по [install.md](install.md) (тот же `.env`, кроме `data/.ssh` — ключ можно перенести или создать новый), перед первым запуском положите восстановленную базу в `data/tracker.db`, затем поменяйте A-запись DNS.

## Токен Claude

`claude setup-token` выдаёт токен на год. Когда он истечёт, Claude перестанет отвечать: у источников появится ошибка «Claude: …», а в настройках вызовы будут неудачными. Обновление:

1. На своём компьютере снова `claude setup-token`.
2. На сервере заменить `CLAUDE_CODE_OAUTH_TOKEN` в `.env`.
3. `docker compose up -d` (контейнер перечитает `.env`).

Проверка без расхода лимита:

```bash
docker compose exec app python -c "from tracker.llm import extract, get_backend; print(extract('https://example.ru/p', '<body>Цена 4 990 ₽</body>', get_backend()))"
```

## Журнал и состояние

```bash
docker compose ps                    # healthy — всё в порядке
docker compose logs --tail 100 app   # последние записи трекера
docker compose logs -f app           # следить в реальном времени
cd ~/perkd && docker compose logs --tail 50 caddy   # HTTPS и сертификаты
```

Состояние сервиса без входа: `curl -s https://prices.example.com/health` → `{"status": "ok", "version": "…"}`.

## Частые проблемы

| Признак | Причина | Что делать |
|---|---|---|
| Сайт не открывается, браузер ругается на сертификат | DNS ещё не обновился или закрыты порты 80/443 | `dig +short <домен>` должен вернуть IP сервера; `sudo ufw status`; журнал Caddy |
| `502 Bad Gateway` | трекер не запущен или не в сети `web` | `docker compose ps`; `docker compose up -d`; `docker network inspect web` — там должны быть `caddy` и `price-tracker` |
| При входе «Слишком много неудачных попыток» | 5 неверных паролей за 15 минут | подождать 15 минут или перезапустить контейнер |
| Забыли пароль | — | новый хэш `tracker hash-password` в `.env`, `docker compose up -d` |
| Вверху страницы предупреждение о входе | не задан `TRACKER_PASSWORD_HASH` или `TRACKER_SECRET_KEY` | заполнить `.env` по [install.md](install.md#4-трекер) |
| Сообщения в Telegram не приходят | неверный токен/chat id или вы не написали боту первым | «Настройки» → «Отправить тестовое сообщение» покажет ошибку; отложенные сообщения досылаются каждые 5 минут |
| Все сообщения помечены `[dev]` | `TRACKER_ENV=dev` | `TRACKER_ENV=prod`, `docker compose up -d` |
| У источника ⚠️ «капча» или «HTTP 403» | магазин блокирует автоматические запросы | обычно временно; если держится — магазин не поддерживается (браузер трекер не запускает) |
| ⚠️ «цена не найдена на странице» | магазин поменял вёрстку | Claude подхватит сам, если подключён; иначе — новый парсер ([development.md](development.md#новый-магазин)) |
| ⚠️ «Claude: дневной лимит вызовов Claude исчерпан» | слишком много источников идут через Claude | поднять лимит в «Настройках» или добавить парсер для магазина |
| Резервная копия не уходит в git | deploy key без права записи или не тот репозиторий | ключ в Deploy keys с **Allow write access**; `TRACKER_BACKUP_GIT_REMOTE` в формате `git@github.com:…` |
| Обходы не идут по расписанию | `TRACKER_SCHEDULER_ENABLED=false` | `true` в `.env`; ближайший обход виден на главной |


## Переход на 2.0.0 (переименование)

С версии 2.0.0 проект называется **price-tracker**: новое имя контейнера и папки. Данные (`data/`) и `.env` переезжают вместе с папкой. Простой — около минуты.

```bash
# 1. Остановить трекер под старым именем
cd ~/perkd-prices && docker compose down

# 2. Переименовать папку и адрес репозитория
cd ~ && mv perkd-prices price-tracker && cd price-tracker
git remote set-url origin https://github.com/sermel-llm/price-tracker.git

# 3. Новая версия трекера (контейнер price-tracker)
git fetch --tags && git checkout v2.0.0 && docker compose up -d --build

# 4. Caddy: новое имя трекера в Caddyfile
cd ~/perkd && git pull && docker compose restart caddy

# 5. Проверка
curl -s https://prices.<домен>/health
```

Откат: `docker compose down` в `~/price-tracker`, `git checkout v1.7.1 && docker compose up -d --build` (контейнер снова `perkd-prices`), в `~/perkd` — `git checkout` предыдущего коммита и `docker compose restart caddy`.
