"""Нормализация ссылок на товары."""

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Параметры рекламы и аналитики: на цену не влияют, но делают одну ссылку «разными»
_TRACKING = {"yclid", "gclid", "fbclid", "_openstat"}


def clean_url(url: str) -> str:
    """Убирает пробелы, якорь (#...) и параметры отслеживания (utm_source и т. п.)."""
    parts = urlparse(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not (key.lower().startswith("utm_") or key.lower() in _TRACKING)
    ]
    return urlunparse(parts._replace(query=urlencode(query), fragment=""))


def domain_of(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")
