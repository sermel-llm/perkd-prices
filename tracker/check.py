from collections.abc import Callable
from dataclasses import dataclass

import httpx

from tracker.fetch import FetchError, fetch
from tracker.llm import LlmError
from tracker.models import SourceMethod
from tracker.parsers import fetch_url, parse
from tracker.parsers.base import PriceResult

# Claude как извлекатель: (url, html) → цена или LlmError
LlmExtract = Callable[[str, str], PriceResult]


@dataclass
class CheckResult:
    price: PriceResult | None = None
    error: str | None = None
    method: SourceMethod = SourceMethod.PARSER
    # Парсер не нашёл цену на полученной странице — Claude мог бы помочь
    llm_could_help: bool = False

    @property
    def ok(self) -> bool:
        return self.price is not None


def _parse(url: str, html: str) -> str | PriceResult:
    result = parse(url, html)
    if result is None:
        return "цена не найдена на странице"
    if result.sale_price and result.sale_price > result.regular_price:
        return "подозрительно: цена со скидкой выше обычной"
    return result


def check_source(
    url: str,
    client: httpx.Client | None = None,
    llm: LlmExtract | None = None,
    method: SourceMethod = SourceMethod.PARSER,
) -> CheckResult:
    """Скачать страницу и извлечь цену. Ошибки возвращаются текстом, а не исключением.

    method=llm — сразу Claude; method=parser — парсер, а при неудаче Claude (если передан).
    Капча и блокировки Claude не обходит: страницы просто нет.
    """
    try:
        html = fetch(fetch_url(url), client)
    except FetchError as e:
        return CheckResult(error=str(e))

    error = None
    if method == SourceMethod.PARSER:
        parsed = _parse(url, html)
        if isinstance(parsed, PriceResult):
            return CheckResult(price=parsed)
        error = parsed
        if llm is None:
            return CheckResult(error=error, llm_could_help=True)

    if llm is None:
        return CheckResult(error="Claude не настроен", method=SourceMethod.LLM)
    try:
        return CheckResult(price=llm(url, html), method=SourceMethod.LLM)
    except LlmError as e:
        text = f"{error}; Claude: {e}" if error else f"Claude: {e}"
        return CheckResult(error=text, method=SourceMethod.LLM)
