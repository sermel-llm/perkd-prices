from collections.abc import Callable
from urllib.parse import urlparse

from tracker.parsers.base import PriceResult
from tracker.parsers.generic import parse_generic
from tracker.parsers.sites.germantools import parse_germantools
from tracker.parsers.sites.kns import parse_kns
from tracker.parsers.sites.technov import parse_technov, technov_api_url, technov_image

SITE_PARSERS = {
    "germantools.ru": parse_germantools,
    "kns.ru": parse_kns,
    "technov-shop.ru": parse_technov,
}

# Сайты, где цена не в HTML, а в JSON, который загружает страница: ссылка → адрес JSON.
# Обход скачивает этот адрес вместо страницы, а парсер сайта разбирает JSON.
SITE_APIS: dict[str, Callable[[str], str | None]] = {
    "technov-shop.ru": technov_api_url,
}

# Картинка товара, когда её нельзя найти в HTML (og:image и т. п.)
SITE_IMAGES: dict[str, Callable[[str], str | None]] = {
    "technov-shop.ru": technov_image,
}


def _domain(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.")


def fetch_url(url: str) -> str:
    """Что скачивать для этой ссылки: саму страницу или JSON сайта."""
    api = SITE_APIS.get(_domain(url))
    return (api and api(url)) or url


def site_image(url: str, text: str) -> str | None:
    finder = SITE_IMAGES.get(_domain(url))
    return finder(text) if finder else None


def parse(url: str, html: str) -> PriceResult | None:
    """Выбирает парсер по домену; для остальных сайтов — универсальный."""
    return SITE_PARSERS.get(_domain(url), parse_generic)(html)
