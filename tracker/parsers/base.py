import re
from dataclasses import dataclass

from tracker.models import Availability

# Убираем все виды пробелов: обычный, неразрывный (\xa0), узкий (\u202f), тонкий (\u2009)
_SPACES = re.compile(r"[\s\u00a0\u202f\u2009]")
# Число: цифры, затем, возможно, точка или запятая и 1–2 цифры копеек
_NUMBER = re.compile(r"\d+(?:[.,]\d{1,2})?")


def parse_price(text: str | int | float | None) -> int | None:
    """Текст цены → копейки. «12 990 ₽» → 1299000, «1 299,50» → 129950."""
    if text is None:
        return None
    if isinstance(text, int | float):
        return round(text * 100)
    match = _NUMBER.search(_SPACES.sub("", text))
    if not match:
        return None
    return round(float(match.group().replace(",", ".")) * 100)


@dataclass
class PriceResult:
    """Что парсер нашёл на странице. Цены — в копейках."""

    regular_price: int | None = None
    sale_price: int | None = None
    availability: Availability = Availability.UNKNOWN

    @property
    def effective_price(self) -> int | None:
        return self.sale_price or self.regular_price
