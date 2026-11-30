import httpx
import pytest
import respx

from tracker.fetch import FetchError, fetch

URL = "https://shop.example/item"


@respx.mock
def test_fetch_ok():
    respx.get(URL).respond(200, text="<html>Цена 100 ₽</html>")
    assert "100" in fetch(URL)


@respx.mock
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"status_code": 403}, "HTTP 403"),
        ({"status_code": 500}, "HTTP 500"),
        ({"status_code": 200, "text": "<title>Captcha</title>"}, "капча"),
        ({"status_code": 200, "text": "<p>Проверяем ваш браузер… Подождите</p>"}, "капча"),
    ],
)
def test_fetch_errors(kwargs, message):
    respx.get(URL).respond(**kwargs)
    with pytest.raises(FetchError, match=message):
        fetch(URL)


@respx.mock
def test_fetch_timeout():
    respx.get(URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(FetchError, match="таймаут"):
        fetch(URL)
