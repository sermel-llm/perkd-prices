from selectolax.lexbor import LexborHTMLParser as HTMLParser

from tracker.models import Availability
from tracker.parsers.base import PriceResult, parse_price


def parse_germantools(html: str) -> PriceResult | None:
    """germantools.ru: цена — из видимого блока основного товара.

    JSON-LD не используем: при повторных визитах (cookies сессии) сайт кладёт
    туда предложение с чужой ценой. Ниже на странице — похожие товары со своими
    itemprop="price", поэтому берём только блок основного товара:
    .block__price--single (без скидки) или --retail (со скидкой и .block__price-old).
    """
    tree = HTMLParser(html)
    block = tree.css_first(".block__price--single, .block__price--retail")
    node = block and block.css_first('[itemprop="price"]')
    price = node and parse_price(node.attributes.get("content") or node.text())
    if not price:
        return None
    old = block.css_first(".block__price-old")
    old_price = parse_price(old.text()) if old else None
    # Индикатор остатка основного товара — в первой строке карточки
    stock = tree.css_first(".card__info-row--first .quantity__text")
    text = stock.text(strip=True).lower() if stock else ""
    if "под заказ" in text:
        availability = Availability.PREORDER
    elif "нет" in text:
        availability = Availability.OUT_OF_STOCK
    elif text:
        availability = Availability.IN_STOCK  # «Много», «Мало»…
    else:
        availability = Availability.UNKNOWN
    if old_price and old_price > price:
        return PriceResult(regular_price=old_price, sale_price=price, availability=availability)
    return PriceResult(regular_price=price, availability=availability)
