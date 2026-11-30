import httpx

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
# Признаки страниц защиты от ботов вместо товара
BOT_MARKERS = (
    "captcha",
    "капча",
    "qrator",
    "cf-challenge",
    "are you a robot",
    "checking your browser",
    "проверяем ваш браузер",  # oldi.ru иногда отдаёт такую заглушку вместо товара
    "ddos-guard",
)


class FetchError(Exception):
    """Страницу не удалось получить. Текст ошибки показываем пользователю."""


def fetch(url: str, client: httpx.Client | None = None) -> str:
    own = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    try:
        response = client.get(url)
    except httpx.TimeoutException as e:
        raise FetchError("таймаут: сайт не ответил за 20 с") from e
    except httpx.HTTPError as e:
        raise FetchError(f"ошибка сети: {type(e).__name__}") from e
    finally:
        if own:
            client.close()

    if response.status_code in (401, 403, 429):
        raise FetchError(f"HTTP {response.status_code}: сайт блокирует запросы (защита от ботов)")
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code}")

    html = response.text
    if any(marker in html[:5000].lower() for marker in BOT_MARKERS):
        raise FetchError("капча или проверка «вы не робот»")
    return html
