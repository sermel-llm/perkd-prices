from pathlib import Path

import pytest
import respx
from sqlalchemy.orm import Session

from tracker.crawl import crawl_all
from tracker.db import Base, make_engine
from tracker.models import Category, Item, Source

KNS = "https://www.kns.ru/product/ssd/"
NIX = "https://www.nix.ru/autocatalog/x.html"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        item = Item(name="SSD", category=Category(name="Накопители"))
        session.add_all(
            [
                Source(item=item, url=KNS, domain="kns.ru"),
                Source(item=item, url=NIX, domain="nix.ru"),
                Source(item=item, url=KNS + "2", domain="kns.ru", enabled=False),
            ]
        )
        session.commit()
        yield session


@respx.mock
def test_crawl_records_prices_and_errors(session):
    respx.get(KNS).respond(200, text=(FIXTURES / "kns_1.html").read_text(encoding="utf-8"))
    respx.get(NIX).respond(403)
    sleeps = []

    report = crawl_all(session, sleep=sleeps.append)

    assert (report.checked, report.failed) == (2, 1)  # выключенный источник пропущен
    kns, nix, _ = session.query(Source).order_by(Source.id).all()
    assert kns.prices[0].effective_price == 3319800
    assert kns.fail_streak == 0 and kns.last_success_at is not None
    assert nix.prices[0].error.startswith("HTTP 403")
    assert nix.fail_streak == 1 and "403" in nix.last_error
    assert sleeps == []  # разные магазины — без паузы


@respx.mock
def test_crawl_pauses_between_same_domain(session):
    html = (FIXTURES / "kns_1.html").read_text(encoding="utf-8")
    session.get(Source, 2).url = KNS + "other"
    session.get(Source, 2).domain = "kns.ru"
    session.commit()
    respx.get(KNS).respond(200, text=html)
    respx.get(KNS + "other").respond(200, text=html)
    sleeps = []

    crawl_all(session, sleep=sleeps.append)

    assert len(sleeps) == 1 and 0 < sleeps[0] <= 2


@respx.mock
def test_error_then_success_resets_streak(session):
    respx.get(NIX).respond(403)
    respx.get(KNS).respond(403)
    crawl_all(session, sleep=lambda _: None)
    respx.get(NIX).respond(200, text=(FIXTURES / "nix_1.html").read_text(encoding="utf-8"))
    crawl_all(session, sleep=lambda _: None)
    nix = session.get(Source, 2)
    assert nix.fail_streak == 0 and nix.last_error is None
    assert session.get(Source, 1).fail_streak == 2


@respx.mock
def test_crawl_sets_baseline_for_imported_item(session):
    respx.get(KNS).respond(200, text=(FIXTURES / "kns_1.html").read_text(encoding="utf-8"))
    respx.get(NIX).respond(403)
    crawl_all(session, sleep=lambda _: None)
    assert session.get(Source, 1).item.baseline_price == 3319800
