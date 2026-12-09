from datetime import datetime
from pathlib import Path

import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from tracker.app import app, format_rub, get_session
from tracker.db import Base, make_engine
from tracker.models import Category, Item, NotificationLog


@pytest.fixture
def client(tmp_path):
    # Отдельная БД-файл на каждый тест: TestClient работает в другом потоке
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)
    with TestSession() as session:
        session.add(Item(name="SSD Samsung 9100 Pro", category=Category(name="Накопители")))
        session.commit()

    def override():
        with TestSession() as session:
            yield session

    app.dependency_overrides[get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_index_lists_items(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Накопители" in response.text
    assert "SSD Samsung 9100 Pro" in response.text


def test_create_category_and_item(client):
    response = client.post("/categories", data={"name": "  Память  "})
    assert response.status_code == 200  # TestClient сам прошёл по редиректу на /
    assert "Память" in response.text

    client.post("/categories", data={"name": "Память"})  # дубль игнорируется
    assert client.get("/").text.count("<h2>Память</h2>") == 1


def test_create_item(client):
    response = client.post("/items", data={"name": "Crucial 16GB", "category_id": 1})
    assert "Crucial 16GB" in response.text


def test_empty_name_rejected(client):
    assert client.post("/categories", data={"name": ""}).status_code == 422


def test_item_page(client):
    response = client.get("/items/1")
    assert response.status_code == 200
    assert "SSD Samsung 9100 Pro" in response.text
    assert "Накопители" in response.text


def test_item_not_found(client):
    assert client.get("/items/999").status_code == 404


def test_delete_item(client):
    response = client.post("/items/1/delete")
    assert "SSD Samsung 9100 Pro" not in response.text
    assert client.get("/items/1").status_code == 404


KNS = "https://www.kns.ru/product/ssd/"
KNS_HTML = (Path(__file__).parent / "fixtures" / "kns_1.html").read_text(encoding="utf-8")


@respx.mock
def test_add_source_scans_and_sets_baseline(client):
    respx.get(KNS).respond(200, text=KNS_HTML)
    response = client.post("/items/1/sources", data={"url": KNS})
    assert response.status_code == 200
    page = response.text
    assert "kns.ru" in page
    assert "36 518 ₽" in page  # обычная цена зачёркнута
    assert "33 198 ₽" in page  # цена со скидкой — она же базовая
    assert "в наличии" in page


@respx.mock
def test_add_source_failure_is_not_saved(client):
    respx.get(KNS).respond(403)
    response = client.post("/items/1/sources", data={"url": KNS})
    assert response.status_code == 400
    assert "HTTP 403" in response.text
    assert "Пока нет источников" in response.text


@respx.mock
def test_duplicate_source_rejected(client):
    respx.get(KNS).respond(200, text=KNS_HTML)
    client.post("/items/1/sources", data={"url": KNS})
    response = client.post("/items/1/sources", data={"url": KNS})
    assert "уже добавлена" in response.text


def test_bad_url_rejected(client):
    response = client.post("/items/1/sources", data={"url": "kns.ru/x"})
    assert "http://" in response.text


@respx.mock
def test_delete_source(client):
    respx.get(KNS).respond(200, text=KNS_HTML)
    client.post("/items/1/sources", data={"url": KNS})
    response = client.post("/sources/1/delete")
    assert "Пока нет источников" in response.text


def test_format_rub():
    assert format_rub(1299000) == "12 990 ₽"
    assert format_rub(129950) == "1 299,50 ₽"
    assert format_rub(None) == "—"


def test_threshold_settings(client):
    response = client.post(
        "/items/1/settings",
        data={"threshold_type": "percent", "threshold_value": "7,5", "in_digest": "true"},
    )
    assert response.status_code == 200
    assert 'value="7,5"' in response.text

    data = {"threshold_type": "rub", "threshold_value": "25 000"}
    response = client.post("/items/1/settings", data=data)
    assert "25 000 ₽ или ниже" in response.text
    assert "Отслеживается" in response.text  # без поля in_digest отслеживание не меняется


def test_threshold_settings_validation(client):
    data = {"threshold_type": "percent", "threshold_value": "150"}
    response = client.post("/items/1/settings", data=data)
    assert response.status_code == 400
    assert "от 0 до 100" in response.text


@respx.mock
def test_index_shows_best_price(client):
    respx.get(KNS).respond(200, text=KNS_HTML)
    client.post("/items/1/sources", data={"url": KNS})
    page = client.get("/").text
    assert "33 198 ₽" in page
    assert "kns.ru" in page


def test_format_local():
    from tracker.app import format_local

    assert format_local(datetime(2026, 11, 30, 10, 46)) == "30.11 13:46"  # UTC → Москва
    assert format_local(None) == "—"


def test_format_percent():
    from tracker.app import format_percent

    assert format_percent(750) == "7,5"
    assert format_percent(1000) == "10"


@respx.mock
def test_item_page_has_chart(client):
    assert "График появится" in client.get("/items/1").text
    respx.get(KNS).respond(200, text=KNS_HTML)
    page = client.post("/items/1/sources", data={"url": KNS}).text
    assert 'id="price-chart"' in page
    assert client.get("/static/chart.umd.min.js").status_code == 200


SETTINGS_FORM = {
    "crawl_times": "8:00, 20:00,14:00",
    "digest_times": "20:30",
    "quiet_start": "23:00",
    "quiet_end": "08:00",
    "llm_daily_limit": "5",
    "heartbeat": "true",
}


def test_settings_defaults(client):
    page = client.get("/settings").text
    assert 'value="08:00, 14:00, 20:00"' in page
    assert 'value="20"' in page


def test_settings_save_normalizes_times(client):
    page = client.post("/settings", data=SETTINGS_FORM).text
    assert "Сохранено" in page
    assert 'value="08:00, 14:00, 20:00"' in page
    assert 'value="5"' in page
    assert page.count("checked") == 1  # heartbeat включён, «только изменения» — нет


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("crawl_times", "25:00", "время обходов"),
        ("digest_times", "вечером", "время сводки"),
        ("quiet_start", "23:00, 01:00", "тихие часы"),
    ],
)
def test_settings_validation(client, field, value, message):
    response = client.post("/settings", data={**SETTINGS_FORM, field: value})
    assert response.status_code == 400
    assert message in response.text
    assert 'value="08:00, 14:00, 20:00"' in client.get("/settings").text  # ничего не сохранилось


def test_crawl_button(client, monkeypatch):
    calls = []
    monkeypatch.setattr("tracker.app.run_crawl_in_background", lambda *a: calls.append(a))
    page = client.post("/crawl").text
    assert calls == [()]
    assert "Обновить сейчас" in page


def test_export_import_via_web(client):
    client.post("/items/1/settings", data={"threshold_type": "rub", "threshold_value": "25000"})
    response = client.get("/export.toml")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert 'threshold = "25000"' in response.text

    text = response.text.replace("SSD Samsung 9100 Pro", "SSD Новый")
    files = {"file": ("items.toml", text.encode(), "application/toml")}
    page = client.post("/import", files=files).text
    assert "новых товаров 1" in page
    assert "SSD Новый" in client.get("/").text


def test_import_error_rolls_back(client):
    bad = (
        '[[item]]\nname = "X"\ncategory = "Импортная"\nthreshold = "1000"\n\n'
        '[[item]]\nname = "Y"\ncategory = "Z"\nthreshold = "abc"'
    )
    page = client.post("/import", files={"file": ("x.toml", bad.encode())}).text
    assert "Импорт не выполнен" in page
    assert "Импортная" not in client.get("/").text  # первый товар тоже не сохранился


def test_delete_empty_category_only(client):
    client.post("/categories", data={"name": "Пустая"})
    page = client.get("/").text
    assert page.count("Удалить категорию") == 1  # у «Накопителей» есть товар — кнопки нет
    assert client.post("/categories/1/delete").status_code == 400
    page = client.post("/categories/2/delete").text
    assert "Пустая" not in page


@respx.mock
def test_add_source_cleans_url(client):
    respx.get(KNS).respond(200, text=KNS_HTML)
    page = client.post("/items/1/sources", data={"url": KNS + "?utm_source=google#top"}).text
    assert f'href="{KNS}"' in page


def test_telegram_test_button_without_token(client, monkeypatch):
    from tracker.settings import get_settings

    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", "")
    get_settings.cache_clear()
    try:
        page = client.get("/settings").text
        assert "Бот не настроен" in page
        page = client.post("/settings/telegram-test").text
        assert "не настроен" in page
    finally:
        get_settings.cache_clear()


def test_version_in_footer(client):
    from tracker import __version__

    assert f"price-tracker {__version__}" in client.get("/").text


def test_add_source_offers_claude_when_parser_fails(client, monkeypatch):
    from tracker.llm import parse_reply

    url = "https://shop.example/p/1"
    page = "<html><body>Цена 4 990 ₽</body></html>"

    class Fake:
        available = True

        def __init__(self, session):
            pass

        def __call__(self, u, h):
            return parse_reply('{"regular_price": 4990}')

    monkeypatch.setattr("tracker.app.Extractor", Fake)
    client.post("/categories", data={"name": "Инструмент"})
    client.post("/items", data={"name": "Дрель", "category_id": 1})
    with respx.mock:
        respx.get(url).respond(200, text=page)
        r = client.post("/items/1/sources", data={"url": url})
        assert "Попробовать через Claude" in r.text
        r = client.post("/items/1/sources", data={"url": url, "use_llm": "true"})
    assert r.status_code == 200
    page_html = client.get("/items/1").text
    assert 'title="цену извлекает Claude"' in page_html and format_rub(499000) in page_html


def test_settings_shows_claude_status(client):
    assert "Claude не подключён" in client.get("/settings").text


def test_style_assets_are_served(client):
    for path in ("/static/perkd.css", "/static/icons.svg", "/static/fonts/Geist-Variable.woff2"):
        assert client.get(path).status_code == 200, path
    page = client.get("/").text
    assert "/static/perkd.css" in page and 'href="/static/icons.svg#' in page


def test_events_page_and_journal(client):
    from tracker.app import journal_text
    from tracker.models import NotificationLog

    urgent = NotificationLog(
        kind="urgent", key="k1", text="🔥 <b>Новый исторический минимум</b>\nSSD: <b>25 768 ₽</b>"
    )
    digest = NotificationLog(kind="digest", key="k2", text="📊 <b>Сводка цен — 30.11</b>\n\nSSD")
    assert journal_text(urgent) == "Новый исторический минимум · SSD: 25 768 ₽"
    assert journal_text(digest) == "Сводка цен — 30.11"
    assert client.get("/events").status_code == 200
    assert "Сообщений пока не было" in client.get("/events").text


def test_format_delta():
    from tracker.app import delta_percent, format_delta

    assert format_delta(delta_percent(2576800, 2663400)) == "−3,3%"
    assert format_delta(delta_percent(110, 100)) == "+10,0%"
    assert format_delta(delta_percent(None, 100)) == "—"


def test_favicon_is_public(client):
    assert client.get("/favicon.ico").headers["content-type"] == "image/vnd.microsoft.icon"
    assert client.get("/static/favicon.svg").status_code == 200
    assert 'rel="icon"' in client.get("/").text


def test_index_columns_and_trend(client):
    from tracker.app import trend

    client.post("/categories", data={"name": "ПК"})
    page = client.get("/").text
    for column in ["Текущая цена", "Динамика", "Ист. минимум", "Отслеживание", "Ошибки"]:
        assert column in page or "В категории пока нет товаров" in page
    assert 'class="badge ok"' in trend(-2.6) and "2,6%" in trend(-2.6)
    assert 'class="badge err"' in trend(18.4) and "trending-up" in trend(18.4)
    assert "faint" in trend(None)


def test_track_toggle(client):
    page = client.post("/items/1/track", data={"on": "false"}, follow_redirects=True).text
    assert "Отслеживать" in page and 'action="/items/1/settings"' not in page
    page = client.post("/items/1/track", data={"on": "true"}, follow_redirects=True).text
    assert "Отслеживается" in page and "Цена не выше" in page


def test_settings_panels_and_claude_limit(client, monkeypatch, tmp_path):
    from datetime import date, timedelta

    from tracker import backup
    from tracker.settings import get_settings

    page = client.get("/settings").text
    for panel in ['id="schedule"', 'id="toml"', 'id="telegram"', 'id="claude"', 'id="github"']:
        assert panel in page
    assert page.index('id="schedule"') < page.index('id="toml"') < page.index('id="telegram"')

    page = client.post("/settings/llm", data={"llm_daily_limit": "7"}, follow_redirects=True).text
    assert "из 7" in page or 'value="7"' in page

    issued = date.today() - timedelta(days=350)
    monkeypatch.setenv("TRACKER_CLAUDE_TOKEN_ISSUED", issued.isoformat())
    monkeypatch.setenv("TRACKER_BACKUP_GIT_REMOTE", "git@github.com:me/data.git")
    get_settings.cache_clear()
    settings = get_settings()
    settings.backup_dir.mkdir(parents=True, exist_ok=True)
    backup.write_git_status(settings, ok=True)
    backup.write_git_status(settings, ok=False, error="git push: denied")
    status = backup.read_git_status(settings)
    assert status["ok"] is False and status["last_ok_at"] is not None
    page = client.get("/settings").text
    assert "git@github.com:me/data.git" in page and "git push: denied" in page


def test_journal_skips_brand_line():
    from tracker.app import journal_text

    row = NotificationLog(
        kind="digest",
        text='🟩 <a href="x">perkd</a> / price-tracker\n<b>Ежедневная сводка цен — 05.12</b>',
    )
    assert journal_text(row) == "Ежедневная сводка цен — 05.12"


def test_empty_threshold_value_clears_threshold(client):
    client.post("/items/1/settings", data={"threshold_type": "rub", "threshold_value": "25 000"})
    page = client.post(
        "/items/1/settings",
        data={"threshold_type": "rub", "threshold_value": " "},
        follow_redirects=True,
    ).text
    assert "Порог не задан" in page


def test_percent_threshold_from_price_at_save(client):
    from tracker.models import Availability, PricePoint, Source
    from tracker.pricing import threshold_price

    session = next(app.dependency_overrides[get_session]())  # тестовая БД, не настоящая
    item = session.get(Item, 1)
    source = Source(url="https://kns.ru/x", domain="kns.ru")
    source.prices.append(PricePoint(effective_price=2576800, availability=Availability.IN_STOCK))
    item.sources.append(source)
    item.baseline_price = 2663400  # старая «базовая» не должна влиять
    session.commit()

    client.post("/items/1/settings", data={"threshold_type": "percent", "threshold_value": "10"})
    page = client.get("/items/1").text
    assert "от 25 768 ₽ на момент сохранения" in page.replace("\xa0", " ")
    assert "базов" not in page.lower()
    session.expire_all()
    assert threshold_price(session.get(Item, 1)) == 2319100  # 25 768 − 10% ≈ 23 191


def test_empty_token_date_means_not_set(monkeypatch):
    from tracker.settings import Settings

    monkeypatch.setenv("TRACKER_CLAUDE_TOKEN_ISSUED", "")
    assert Settings().claude_token_issued is None


def _broken_source(client):
    from tracker.models import Availability, PricePoint, Source

    session = next(app.dependency_overrides[get_session]())  # тестовая БД
    item = session.get(Item, 1)
    ok = Source(url="https://ok.ru/x", domain="ok.ru")
    ok.prices.append(PricePoint(effective_price=3000000, availability=Availability.IN_STOCK))
    broken = Source(url="https://dns.ru/x", domain="dns.ru", last_error="HTTP 401", fail_streak=3)
    item.sources += [ok, broken]
    session.commit()
    return session, broken.id


def test_manual_price_counts_in_best_and_replaces_same_day(client):
    from tracker.models import PricePoint, SourceMethod
    from tracker.pricing import best_price

    session, source_id = _broken_source(client)
    page = client.get("/items/1").text
    assert f'action="/sources/{source_id}/manual"' in page  # поле только у источника с ошибкой
    assert page.count('<div popover id="manual-') == 1 and "Добавить вручную" in page

    client.post(f"/sources/{source_id}/manual", data={"price": "28 990"})
    client.post(f"/sources/{source_id}/manual", data={"price": "27 500"})  # тот же день — замена
    session.expire_all()
    manual = session.query(PricePoint).filter_by(method=SourceMethod.MANUAL).all()
    assert [p.effective_price for p in manual] == [2750000]
    best = best_price(session.get(Item, 1))
    assert best.price == 2750000 and best.source.domain == "dns.ru"
    page = client.get("/items/1").text
    assert "Вручную" in page and 'value="27 500"' in page.replace("\xa0", " ")


def test_manual_price_validation_and_expiry(client, monkeypatch):
    from datetime import timedelta

    from tracker import pricing

    session, source_id = _broken_source(client)
    response = client.post(f"/sources/{source_id}/manual", data={"price": "abc"})
    assert response.status_code == 400 and "укажите цену" in response.text

    client.post(f"/sources/{source_id}/manual", data={"price": "1 000"})
    session.expire_all()
    assert pricing.best_price(session.get(Item, 1)).price == 100000
    tomorrow = pricing.local_today() + timedelta(days=1)
    monkeypatch.setattr(pricing, "local_today", lambda: tomorrow)
    session.expire_all()
    assert (
        pricing.best_price(session.get(Item, 1)).price == 3000000
    )  # вчерашняя ручная не действует


def test_manual_price_can_be_deleted(client):
    from tracker.pricing import best_price

    session, source_id = _broken_source(client)
    client.post(f"/sources/{source_id}/manual", data={"price": "1 000"})
    assert f"/sources/{source_id}/manual/delete" in client.get("/items/1").text
    client.post(f"/sources/{source_id}/manual/delete")
    session.expire_all()
    assert best_price(session.get(Item, 1)).price == 3000000


def test_crawl_item_and_category(client, monkeypatch):
    calls = []
    monkeypatch.setattr("tracker.app.run_crawl_in_background", lambda *a: calls.append(a))
    client.post("/items/1/crawl")
    client.post("/categories/1/crawl")
    assert calls == [
        ({1}, "товара «SSD Samsung 9100 Pro»", "item:1"),
        ({1}, "категории «Накопители»", "category:1"),
    ]
    assert client.post("/categories/99/crawl").status_code == 404


def test_crawl_status(client):
    status = client.get("/crawl/status").json()
    assert status["running"] is False
    assert {"done", "total", "scope", "key", "finished_ago"} <= status.keys()


def test_rename_item_and_category(client):
    client.post("/items/1/rename", data={"name": "  SSD 9100 Pro 2TB "})
    client.post("/items/1/rename", data={"name": "   "})  # пустое — без изменений
    assert "<h1>SSD 9100 Pro 2TB</h1>" in client.get("/items/1").text

    client.post("/categories", data={"name": "Память"})
    client.post("/categories/1/rename", data={"name": "Память"})  # занято — без изменений
    client.post("/categories/1/rename", data={"name": "SSD"})
    page = client.get("/").text
    assert "<h2>SSD</h2>" in page and "<h2>Память</h2>" in page


def test_item_image_upload_and_delete(client):
    from test_images import png

    assert client.get("/items/1/image").status_code == 404
    client.post("/items/1/image", files={"file": ("a.png", png(), "image/png")})
    response = client.get("/items/1/image")
    assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    assert (
        client.get(
            "/items/1/image", headers={"If-None-Match": response.headers["etag"]}
        ).status_code
        == 304
    )
    assert "/items/1/image?v=" in client.get("/").text  # миниатюра в списке

    page = client.post("/items/1/image", files={"file": ("a.png", b"oops", "image/png")}).text
    assert "это не картинка" in page

    client.post("/items/1/image/delete")
    assert client.get("/items/1/image").status_code == 404


def test_manual_price_popover_suggests_previous_price(client):
    from tracker.models import PricePoint, Source

    session = next(app.dependency_overrides[get_session]())
    source = Source(item_id=1, url="https://www.dns-shop.ru/p/", domain="dns-shop.ru", enabled=True)
    source.last_error = "HTTP 401"
    session.add(source)
    session.add(
        PricePoint(
            source=source,
            checked_at=datetime(2026, 12, 1),
            regular_price=2599900,
            effective_price=2599900,
        )
    )
    session.commit()
    page = client.get("/items/1").text
    assert "autofocus" in page
    assert "Предыдущая цена: <strong>25 999 ₽</strong></span>" in page
    assert "f.value = '25 999'" in page


def test_only_running_scope_button_spins(client, monkeypatch):
    import tracker.crawl as crawl_module

    monkeypatch.setattr("tracker.app.is_crawl_running", lambda: True)
    monkeypatch.setattr(crawl_module, "progress", crawl_module.Progress(key="category:1"))
    page = client.get("/").text
    assert 'class="btn ghost sm spinning" data-crawl-btn="category:1"' in page
    assert 'class="btn primary" data-crawl-btn="all" disabled' in page


@respx.mock
def test_add_source_without_check_when_shop_blocks(client):
    url = "https://www.onlinetrade.ru/catalogue/ps5-1.html"
    respx.get(url).respond(403)
    page = client.post("/items/1/sources", data={"url": url}).text
    assert "Добавить без проверки" in page

    response = client.post(
        "/items/1/sources",
        data={"url": url, "manual": "true", "reason": "HTTP 403: сайт блокирует запросы"},
        follow_redirects=False,
    )
    assert response.status_code == 303 and "?enter=" in response.headers["location"]
    page = client.get("/items/1").text
    assert "onlinetrade.ru" in page and "HTTP 403: сайт блокирует запросы" in page
    assert "Добавить вручную" in page
