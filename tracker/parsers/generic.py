import json

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from tracker.models import Availability
from tracker.parsers.base import PriceResult, parse_price

_AVAILABILITY = {
    "instock": Availability.IN_STOCK,
    "outofstock": Availability.OUT_OF_STOCK,
    "soldout": Availability.OUT_OF_STOCK,
    "preorder": Availability.PREORDER,
}


def parse_availability(value: str | None) -> Availability:
    """«https://schema.org/InStock» → IN_STOCK."""
    if not value:
        return Availability.UNKNOWN
    key = value.rsplit("/", 1)[-1].lower()
    return _AVAILABILITY.get(key, Availability.UNKNOWN)


def _iter_products(data):
    """Находит все объекты Product в JSON-LD (бывают списки и @graph)."""
    if isinstance(data, list):
        for entry in data:
            yield from _iter_products(entry)
    elif isinstance(data, dict):
        types = data.get("@type")
        types = types if isinstance(types, list) else [types]
        if "Product" in types:
            yield data
        if "@graph" in data:
            yield from _iter_products(data["@graph"])


def from_jsonld(tree: HTMLParser) -> PriceResult | None:
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text())
        except ValueError:
            continue  # битый JSON на странице — не повод падать
        for product in _iter_products(data):
            offers = product.get("offers") or {}
            offer = offers[0] if isinstance(offers, list) and offers else offers
            price = parse_price(offer.get("price") or offer.get("lowPrice"))
            if price:
                return PriceResult(
                    regular_price=price,
                    availability=parse_availability(offer.get("availability")),
                )
    return None


def from_microdata(tree: HTMLParser) -> PriceResult | None:
    node = tree.css_first('[itemprop="price"]')
    if node is None:
        return None
    price = parse_price(node.attributes.get("content") or node.text())
    if not price:
        return None
    avail = tree.css_first('[itemprop="availability"]')
    value = avail and (avail.attributes.get("href") or avail.attributes.get("content"))
    return PriceResult(regular_price=price, availability=parse_availability(value))


def from_meta(tree: HTMLParser) -> PriceResult | None:
    for name in ("product:price:amount", "og:price:amount"):
        node = tree.css_first(f'meta[property="{name}"]')
        if node and (price := parse_price(node.attributes.get("content"))):
            return PriceResult(regular_price=price)
    return None


def parse_generic(html: str) -> PriceResult | None:
    tree = HTMLParser(html)
    for strategy in (from_jsonld, from_microdata, from_meta):
        if result := strategy(tree):
            return result
    return None
