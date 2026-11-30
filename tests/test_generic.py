from tracker.models import Availability
from tracker.parsers.generic import parse_availability, parse_generic

JSONLD = """<script type="application/ld+json">
{"@context": "https://schema.org", "@graph": [
  {"@type": "BreadcrumbList"},
  {"@type": "Product", "name": "SSD",
   "offers": {"@type": "Offer", "price": "5490", "availability": "https://schema.org/InStock"}}
]}</script>"""

MICRODATA = """<div itemscope itemtype="https://schema.org/Product">
  <span itemprop="price" content="12990.00">12 990 ₽</span>
  <link itemprop="availability" href="https://schema.org/OutOfStock">
</div>"""

META = '<meta property="product:price:amount" content="799">'


def test_jsonld_with_graph():
    result = parse_generic(JSONLD)
    assert result.regular_price == 549000
    assert result.availability == Availability.IN_STOCK


def test_microdata():
    result = parse_generic(MICRODATA)
    assert result.regular_price == 1299000
    assert result.availability == Availability.OUT_OF_STOCK


def test_meta():
    assert parse_generic(META).regular_price == 79900


def test_broken_jsonld_falls_back_to_microdata():
    html = '<script type="application/ld+json">{broken</script>' + MICRODATA
    assert parse_generic(html).regular_price == 1299000


def test_nothing_found():
    assert parse_generic("<p>Нет цены</p>") is None


def test_parse_availability():
    assert parse_availability("http://schema.org/PreOrder") == Availability.PREORDER
    assert parse_availability(None) == Availability.UNKNOWN
