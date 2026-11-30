"""Отправка сообщений в Telegram (Bot API, метод sendMessage).

Токен и chat id — из настроек (.env). Токен не попадает ни в тексты ошибок, ни в журнал:
он часть адреса запроса, поэтому исключения httpx не пробрасываются наружу.
"""

import html

import httpx

from tracker.settings import get_settings

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
# Telegram не принимает сообщения длиннее 4096 символов
MAX_LENGTH = 4096


class TelegramError(Exception):
    """Сообщение не отправлено. Текст безопасно показывать: в нём нет токена."""


def is_configured() -> bool:
    settings = get_settings()
    return bool(settings.telegram_bot_token and settings.telegram_chat_id)


def escape(text: str) -> str:
    """Экранирование для parse_mode=HTML: названия товаров могут содержать < > &."""
    return html.escape(text, quote=False)


def split_text(text: str) -> list[str]:
    """Делит длинный текст на части по строкам, чтобы каждая влезла в одно сообщение."""
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > MAX_LENGTH:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:MAX_LENGTH])
            line = line[MAX_LENGTH:]
        if len(current) + len(line) > MAX_LENGTH:
            parts.append(current)
            current = ""
        current += line
    if current:
        parts.append(current)
    return parts


def send_message(
    text: str,
    buttons: list[tuple[str, str]] | None = None,
    client: httpx.Client | None = None,
) -> None:
    """Отправить HTML-сообщение; кнопки-ссылки (текст, url) — под последней частью."""
    settings = get_settings()
    if not is_configured():
        raise TelegramError("Telegram не настроен: нет токена бота или chat id в .env")
    token = settings.telegram_bot_token.get_secret_value()
    if settings.env != "prod":
        text = f"<i>[{escape(settings.env)}]</i> {text}"

    own = client is None
    client = client or httpx.Client(timeout=20)
    try:
        parts = split_text(text)
        for number, part in enumerate(parts, start=1):
            payload = {
                "chat_id": settings.telegram_chat_id,
                "text": part,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if buttons and number == len(parts):
                # по две кнопки в ряд
                rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
                payload["reply_markup"] = {
                    "inline_keyboard": [[{"text": t, "url": u} for t, u in row] for row in rows]
                }
            _post(client, API_URL.format(token=token), payload)
    finally:
        if own:
            client.close()


def _post(client: httpx.Client, url: str, payload: dict) -> None:
    try:
        response = client.post(url, json=payload)
    except httpx.TimeoutException:
        raise TelegramError("Telegram не ответил за 20 с") from None
    except httpx.HTTPError as e:
        raise TelegramError(f"ошибка сети при обращении к Telegram: {type(e).__name__}") from None
    if response.status_code != 200:
        try:
            description = response.json().get("description", "")
        except ValueError:
            description = ""
        raise TelegramError(f"Telegram {response.status_code}: {description}".rstrip(": "))
