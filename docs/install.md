# Установка с нуля

Пошаговая инструкция для человека, у которого есть только аккаунт у хостинга и домен. Время — около часа, из них половина — ожидание DNS и сборки.

Что получится: `https://prices.<ваш домен>` с входом по паролю, обходы магазинов по расписанию, сообщения в Telegram, ночные зашифрованные копии базы.

## 0. Что понадобится

| Что | Зачем | Где взять |
|---|---|---|
| VPS: Ubuntu 24.04, от 1 ГБ памяти (лучше 2), 10 ГБ диска | здесь работает трекер | любой хостинг; ближе к магазинам — лучше (меньше блокировок зарубежных адресов) |
| Домен или поддомен | адрес сайта и HTTPS | регистратор доменов; нужна возможность добавить A-запись |
| Аккаунт GitHub | код и резервные копии | github.com |
| Бот Telegram | уведомления | @BotFather |
| Аккаунт Claude (необязательно) | запасной разбор цены | claude.ai; без него работают только парсеры |

Секреты (пароль, токены, ключи) вводятся только в файл `.env` на сервере. Не отправляйте их в чаты, issues и коммиты.

## 1. Сервер

Подключитесь к серверу (`ssh root@<IP>`), создайте обычного пользователя и дайте ему вход по ключу:

```bash
adduser user && usermod -aG sudo user
mkdir -p /home/user/.ssh && cp ~/.ssh/authorized_keys /home/user/.ssh/ 2>/dev/null
nano /home/user/.ssh/authorized_keys   # добавьте свой публичный ключ (~/.ssh/id_ed25519.pub со своего компьютера)
chown -R user:user /home/user/.ssh && chmod 700 /home/user/.ssh && chmod 600 /home/user/.ssh/authorized_keys
```

**Проверьте вход в новом окне** (`ssh user@<IP>`) — и только после этого выключайте вход по паролю и для root:

```bash
sudo nano /etc/ssh/sshd_config   # PasswordAuthentication no, PermitRootLogin no
sudo systemctl restart ssh
```

> Если выключить пароль, не проверив ключ, вы потеряете доступ к серверу. Держите открытой одну рабочую сессию, пока не убедитесь, что вход по ключу работает.

Брандмауэр — только SSH и веб:

```bash
sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443 && sudo ufw enable
```

Docker и Compose (официальный репозиторий Docker, инструкция на docs.docker.com → «Install Docker Engine on Ubuntu»), затем:

```bash
sudo usermod -aG docker user   # перезайдите по SSH, чтобы группа применилась
docker compose version
```

## 2. DNS

У регистратора домена создайте **A-запись**: имя `prices` (или своё), значение — IP сервера. Проверка (через несколько минут, иногда до часа):

```bash
dig +short prices.example.com   # должен вернуть IP сервера
```

## 3. Инфраструктура perkd (HTTPS)

```bash
cd ~ && git clone https://github.com/sermel-llm/perkd.git && cd perkd
cp .env.example .env && nano .env
```

В `.env`: `ACME_EMAIL` — почта для Let's Encrypt (уведомления о сертификате), `PRICES_DOMAIN` — ваш поддомен. Запуск:

```bash
docker compose up -d
```

Caddy получит сертификат, как только откроется трекер (шаг 5).

## 4. Трекер

```bash
cd ~ && git clone https://github.com/sermel-llm/price-tracker.git && cd price-tracker
git checkout v1.2.2            # последняя версия — в CHANGELOG.md
cp .env.example .env
docker compose build
```

Заполните `.env` (`nano .env`):

**Основное**

- `TRACKER_ENV=prod`, `TRACKER_COOKIE_SECURE=true`.
- `TRACKER_TIMEZONE` — ваш часовой пояс (`Europe/Moscow`).

**Пароль и секрет сессии** — команды выводят готовые строки, вставьте их целиком (с кавычками):

```bash
docker compose run --rm --entrypoint tracker app hash-password
docker compose run --rm --entrypoint tracker app secret-key
```

**Telegram**

1. В @BotFather: `/newbot` → токен в `TRACKER_TELEGRAM_BOT_TOKEN`.
2. Напишите своему боту любое сообщение, затем узнайте свой chat id (например, через @userinfobot) → `TRACKER_TELEGRAM_CHAT_ID`.
3. Необязательно: `TRACKER_PUBLIC_URL=https://prices.<домен>` и `TRACKER_PERKD_URL=https://<домен>` — тогда в сводке «perkd / price-tracker» и «Подробности» об ошибках станут ссылками.

**Резервные копии** (рекомендуется):

1. Ключ шифрования — **на своём компьютере**, не на сервере: `age-keygen -o backup-key.txt`. Строку `age1…` из вывода впишите в `TRACKER_BACKUP_AGE_RECIPIENT`. Сам `backup-key.txt` положите в менеджер паролей: без него копии не расшифровать.
2. На GitHub создайте **приватный** репозиторий, например `prices-data`.
3. Ключ доступа на сервере:
   ```bash
   mkdir -p data/.ssh && ssh-keygen -t ed25519 -f data/.ssh/backup_key -N "" -C perkd-backup
   cat data/.ssh/backup_key.pub
   ```
   Добавьте выведенный ключ в репозиторий: Settings → Deploy keys → Add, отметьте **Allow write access**.
4. `TRACKER_BACKUP_GIT_REMOTE=git@github.com:<вы>/prices-data.git`.

**Claude** (необязательно): на компьютере, где вы вошли в Claude Code, выполните `claude setup-token` и впишите токен в `CLAUDE_CODE_OAUTH_TOKEN`. Токен действует год (см. [эксплуатацию](operations.md#токен-claude)).

## 5. Запуск

```bash
docker compose up -d
docker compose logs -f app     # Ctrl+C — выйти из журнала
```

В журнале — `alembic upgrade` и `Uvicorn running on http://0.0.0.0:8000`.

## 6. Проверка

- [ ] `https://prices.example.com` открывается с замком, без входа перекидывает на `/login`.
- [ ] Вход паролем работает; в подвале — номер версии.
- [ ] «Настройки» → «Отправить тестовое сообщение» — сообщение пришло без пометки `[dev]`.
- [ ] «Настройки» → «Сделать копию сейчас» — в приватном репозитории появился `tracker.db.age`.
- [ ] Раздел «Claude» в настройках: «Claude подключён» (если вписан токен).
- [ ] Добавьте товар и ссылку — цена найдена сразу.
- [ ] `sudo reboot`, через минуту сайт снова работает.

Что делать дальше — обновления, откат, восстановление: [operations.md](operations.md).
