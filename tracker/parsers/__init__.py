from urllib.parse import urlparse

from tracker.parsers.base import PriceResult
from tracker.parsers.generic import parse_generic
from tracker.parsers.sites.germantools import parse_germantools
from tracker.parsers.sites.kns import parse_kns

SITE_PARSERS = {
    "germantools.ru": parse_germantools,
    "kns.ru": parse_kns,
}


def parse(url: str, html: str) -> PriceResult | None:
    """Выбирает парсер по домену; для остальных сайтов — универсальный."""
    domain = urlparse(url).netloc.removeprefix("www.")
    return SITE_PARSERS.get(domain, parse_generic)(html)
