from dataclasses import dataclass

import httpx

from tracker.fetch import FetchError, fetch
from tracker.parsers import parse
from tracker.parsers.base import PriceResult


@dataclass
class CheckResult:
    price: PriceResult | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.price is not None


def check_source(url: str, client: httpx.Client | None = None) -> CheckResult:
    """Скачать страницу и извлечь цену. Ошибки возвращаются текстом, а не исключением."""
    try:
        html = fetch(url, client)
    except FetchError as e:
        return CheckResult(error=str(e))
    result = parse(url, html)
    if result is None:
        return CheckResult(error="цена не найдена на странице")
    if result.sale_price and result.sale_price > result.regular_price:
        return CheckResult(error="подозрительно: цена со скидкой выше обычной")
    return CheckResult(price=result)
