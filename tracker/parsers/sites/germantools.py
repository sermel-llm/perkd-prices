from selectolax.lexbor import LexborHTMLParser as HTMLParser

from tracker.models import Availability
from tracker.parsers.base import PriceResult, parse_price


def parse_germantools(html: str) -> PriceResult | None:
    """germantools.ru: цена — из видимого блока основного товара.

    JSON-LD не используем: при повторных визитах (cookies сессии) сайт кладёт
    туда предложение с чужой ценой. Ниже на странице — похожие товары со своими
    itemprop="price", поэтому берём только блок .block__price--retail.
    """
    tree = HTMLParser(html)
    node = tree.css_first('.block__price--retail [itemprop="price"]')
    price = node and parse_price(node.attributes.get("content") or node.text())
    if not price:
        return None
    stock = tree.css_first(".card__item-quantity .quantity__text")
    text = stock.text(strip=True).lower() if stock else ""
    if "нет" in text:
        availability = Availability.OUT_OF_STOCK
    elif text:
        availability = Availability.IN_STOCK  # «Много», «Мало»…
    else:
        availability = Availability.UNKNOWN
    return PriceResult(regular_price=price, availability=availability)
