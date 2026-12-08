from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy.orm import Session

import tracker.crawl as crawl_module
from tracker.crawl import crawl_all
from tracker.db import Base, make_engine
from tracker.models import Category, CrawlRun, Item, Source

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


@respx.mock
def test_crawl_marks_suspicious_jump_then_confirms_it(session):
    from tracker.models import PricePoint
    from tracker.models import utcnow as now

    kns = session.get(Source, 1)
    session.add(PricePoint(source=kns, checked_at=now(), effective_price=1000000))  # 10 000 ₽
    session.commit()
    respx.get(KNS).respond(200, text=(FIXTURES / "kns_1.html").read_text(encoding="utf-8"))
    respx.get(NIX).respond(403)

    crawl_all(session, sleep=lambda _: None)  # 33 198 ₽ — скачок > 40%
    assert [p.suspicious for p in sorted(kns.prices, key=lambda p: p.id)] == [False, True]

    crawl_all(session, sleep=lambda _: None)  # снова 33 198 ₽ — скачок подтверждён
    assert [p.suspicious for p in sorted(kns.prices, key=lambda p: p.id)] == [False, False, False]


@respx.mock
def test_crawl_report_has_events(session):
    import tracker.crawl as crawl

    respx.get(KNS).respond(403)
    respx.get(NIX).respond(403)
    for _ in range(3):
        report = crawl_all(session, sleep=lambda _: None)
    assert [e.kind for e in report.events] == ["source_failing", "source_failing"]
    assert crawl.last_report is report and report.finished_at is not None
    run = crawl.latest_run(session)  # итог сохранён в базе и переживёт перезапуск
    assert (run.checked, run.failed, len(run.errors)) == (2, 2, 2)
    assert run.events[0]["urgent"] is False and "не проверяется" in run.events[0]["text"]


@respx.mock
def test_crawl_with_app_session_and_existing_history(tmp_path):
    """Регрессия: точки из БД (без пояса) и свежие (с поясом) сравнивались с ошибкой."""
    from sqlalchemy.orm import sessionmaker

    import tracker.crawl as crawl

    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    Base.metadata.create_all(engine)
    AppSession = sessionmaker(bind=engine, expire_on_commit=False)  # как SessionLocal
    html = (FIXTURES / "kns_1.html").read_text(encoding="utf-8")
    respx.get(KNS).respond(200, text=html)
    with AppSession() as s:
        s.add(Source(item=Item(name="SSD", category=Category(name="ПК")), url=KNS, domain="kns.ru"))
        s.commit()
    with AppSession() as s:
        crawl_all(s, sleep=lambda _: None)
    with AppSession() as s:  # история уже в БД, новая точка — в памяти
        report = crawl_all(s, sleep=lambda _: None)
    assert report.errors == []
    assert crawl.last_report is report
    with AppSession() as s:
        assert s.get(Source, 1).prices[0].checked_at.tzinfo is not None


@respx.mock
def test_transient_error_retried_once(session):
    from tracker.crawl import RETRY_DELAY, crawl_all

    html = (FIXTURES / "kns_1.html").read_text(encoding="utf-8")
    captcha = "<html><body>Подтвердите, что вы не робот. captcha</body></html>"
    respx.get(KNS).mock(
        side_effect=[httpx.Response(200, text=captcha), httpx.Response(200, text=html)]
    )
    respx.get(NIX).respond(403)  # не временная ошибка — без повтора
    waits = []
    report = crawl_all(session, sleep=waits.append)
    kns = session.query(Source).filter_by(url=KNS).one()
    assert kns.last_error is None and kns.fail_streak == 0  # вторая попытка удалась
    assert report.failed == 1 and report.errors[0].startswith("nix.ru")
    assert any(w > RETRY_DELAY - 5 for w in waits)
    assert respx.calls.call_count == 3


def test_stale_price_of_failing_source_is_not_best():
    from tracker.models import Availability, Item, PricePoint, Source, utcnow
    from tracker.pricing import best_price, current_point

    cheap = Source(url="https://a.ru", domain="a.ru", last_error="капча", enabled=True)
    now = utcnow()
    cheap.prices.append(
        PricePoint(effective_price=100, availability=Availability.IN_STOCK, checked_at=now)
    )
    normal = Source(url="https://b.ru", domain="b.ru", enabled=True)
    normal.prices.append(
        PricePoint(effective_price=200, availability=Availability.IN_STOCK, checked_at=now)
    )
    item = Item(name="x", sources=[cheap, normal])
    assert current_point(cheap) is None
    assert best_price(item).source.domain == "b.ru"


@respx.mock
def test_crawl_does_not_share_cookies_between_sources(session):
    """germantools с cookies прошлой страницы подменяет цену: каждый источник — с чистого листа."""
    html = (FIXTURES / "kns_1.html").read_text(encoding="utf-8")
    session.get(Source, 2).url = KNS + "other"
    session.get(Source, 2).domain = "kns.ru"
    session.commit()
    sent = []

    def page(request):
        sent.append(request.headers.get("cookie"))
        return httpx.Response(200, text=html, headers={"set-cookie": "SID=1; path=/"})

    respx.get(KNS).mock(side_effect=page)
    respx.get(KNS + "other").mock(side_effect=page)

    crawl_all(session, sleep=lambda _: None)

    assert sent == [None, None]


@respx.mock
def test_crawl_only_selected_items(session):
    """Кнопка «Обновить» у товара: только его источники, без записи «последнего обхода»."""
    other = Item(name="RAM", category=session.get(Category, 1))
    session.add(Source(item=other, url=NIX + "?ram", domain="nix.ru"))
    session.commit()
    respx.get(NIX + "?ram").respond(403)

    report = crawl_all(session, sleep=lambda _: None, item_ids={other.id}, scope="товара «RAM»")

    assert report.checked == 1
    assert crawl_module.progress.total == crawl_module.progress.done == 1
    assert crawl_module.progress.scope == "товара «RAM»"
    assert session.query(CrawlRun).count() == 0
    assert session.get(Source, 1).prices == []  # SSD не трогали
    assert session.get(Source, 2).prices == []
