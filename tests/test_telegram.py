import json

import httpx
import pytest
import respx

from tracker.notify import telegram
from tracker.settings import get_settings

TOKEN = "123456:TEST-token"
API = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TRACKER_TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("TRACKER_ENV", "prod")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def not_configured(monkeypatch):
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TRACKER_TELEGRAM_CHAT_ID", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@respx.mock
def test_send_with_buttons(configured):
    route = respx.post(API).respond(200, json={"ok": True})
    telegram.send_message("<b>SSD</b>", buttons=[("kns.ru", "https://kns.ru/1")] * 3)
    body = json.loads(route.calls[0].request.content)
    assert body["chat_id"] == "42" and body["parse_mode"] == "HTML"
    assert body["text"] == "<b>SSD</b>"  # в prod без пометки [dev]
    assert [len(row) for row in body["reply_markup"]["inline_keyboard"]] == [2, 1]


@respx.mock
def test_dev_prefix(configured, monkeypatch):
    monkeypatch.setenv("TRACKER_ENV", "dev")
    get_settings.cache_clear()
    route = respx.post(API).respond(200, json={"ok": True})
    telegram.send_message("привет")
    assert json.loads(route.calls[0].request.content)["text"].startswith("<i>[dev]</i>")


@respx.mock
def test_long_text_is_split_and_buttons_go_last(configured):
    route = respx.post(API).respond(200, json={"ok": True})
    telegram.send_message(("строка\n" * 1000), buttons=[("a", "https://a.ru")])
    bodies = [json.loads(c.request.content) for c in route.calls]
    assert len(bodies) == 2
    assert "reply_markup" not in bodies[0] and "reply_markup" in bodies[1]


@respx.mock
def test_errors_never_leak_token(configured):
    respx.post(API).respond(401, json={"ok": False, "description": "Unauthorized"})
    with pytest.raises(telegram.TelegramError) as error:
        telegram.send_message("x")
    assert str(error.value) == "Telegram 401: Unauthorized"

    respx.post(API).mock(side_effect=httpx.ConnectError(f"cannot connect to {API}"))
    with pytest.raises(telegram.TelegramError) as error:
        telegram.send_message("x")
    assert TOKEN not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_not_configured(not_configured):
    assert not telegram.is_configured()
    with pytest.raises(telegram.TelegramError, match="не настроен"):
        telegram.send_message("x")


def test_escape():
    assert telegram.escape("SSD <1TB> & co") == "SSD &lt;1TB&gt; &amp; co"
