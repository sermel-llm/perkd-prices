from selectolax.lexbor import LexborHTMLParser as HTMLParser

from tracker.parsers.base import PriceResult, parse_price
from tracker.parsers.generic import parse_generic


def parse_kns(html: str) -> PriceResult | None:
    """kns.ru: itemprop="price" — цена со скидкой, обычная — в span.price-old.

    «Клубная цена» не считается скидкой и игнорируется.
    """
    result = parse_generic(html)
    if result is None:
        return None
    # Первый .price-old на странице — у основного товара (ниже идут похожие товары)
    old = HTMLParser(html).css_first(".price-old")
    old_price = parse_price(old.text()) if old else None
    if old_price and old_price > result.regular_price:
        result.sale_price = result.regular_price
        result.regular_price = old_price
    return result
