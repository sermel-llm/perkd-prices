import json
from datetime import UTC, datetime, timedelta

import pytest
import respx
from sqlalchemy.orm import Session

from tracker.check import check_source
from tracker.crawl import crawl_all
from tracker.db import Base, make_engine
from tracker.llm import ClaudeCli, Extractor, LlmError, page_text, parse_reply
from tracker.models import (
    AppSettings,
    Availability,
    Category,
    Item,
    LlmCall,
    PricePoint,
    Source,
    SourceMethod,
)

URL = "https://shop.example/product/1"
PAGE = (
    "<html><head><title>Дрель</title><script>var x=1</script></head>"
    "<body>Цена 4 990 ₽</body></html>"
)


class FakeBackend:
    def __init__(self, reply: str = '{"regular_price": 4990, "availability": "in_stock"}'):
        self.reply, self.prompts = reply, []

    def ask(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def test_page_text_strips_scripts():
    text = page_text(PAGE)
    assert "Дрель" in text and "4 990" in text
    assert "var x" not in text


def test_page_text_keeps_jsonld():
    html = '<script type="application/ld+json">{"price": "100"}</script><body>x</body>'
    assert '"price"' in page_text(html)


@pytest.mark.parametrize(
    ("reply", "regular", "sale", "availability"),
    [
        (
            '{"regular_price": 4990, "sale_price": null, "availability": "in_stock"}',
            499000,
            None,
            Availability.IN_STOCK,
        ),
        (
            '```json\n{"regular_price": "5 990", "sale_price": 4990}\n```',
            599000,
            499000,
            Availability.UNKNOWN,
        ),
        (
            '{"regular_price": null, "sale_price": 4990, "availability": "bogus"}',
            499000,
            None,
            Availability.UNKNOWN,
        ),
        ('{"regular_price": 4990, "sale_price": 5990}', 499000, None, Availability.UNKNOWN),
    ],
)
def test_parse_reply(reply, regular, sale, availability):
    result = parse_reply(reply)
    assert (result.regular_price, result.sale_price, result.availability) == (
        regular,
        sale,
        availability,
    )


@pytest.mark.parametrize(
    "reply", ["нет цены", '{"regular_price": null}', '{"regular_price": -5}', "[1]"]
)
def test_parse_reply_rejects(reply):
    with pytest.raises(LlmError):
        parse_reply(reply)


def test_extractor_records_calls_and_limit(session):
    session.add(AppSettings(id=1, llm_daily_limit=2))
    extractor = Extractor(session, FakeBackend())
    assert extractor(URL, PAGE).regular_price == 499000
    with pytest.raises(LlmError):
        Extractor(session, FakeBackend("ничего"))(URL, PAGE)
    with pytest.raises(LlmError, match="лимит"):
        extractor(URL, PAGE)
    calls = session.query(LlmCall).all()
    assert [c.ok for c in calls] == [True, False]
    assert calls[1].error == "Claude не вернул JSON"


def test_old_calls_do_not_count(session):
    session.add(AppSettings(id=1, llm_daily_limit=1))
    session.add(LlmCall(url=URL, called_at=datetime.now(UTC) - timedelta(days=2)))
    assert Extractor(session, FakeBackend())(URL, PAGE).regular_price == 499000


def test_extractor_unavailable_when_off(session):
    assert not Extractor(session).available  # тесты: TRACKER_LLM=off


@respx.mock
def test_check_falls_back_to_llm():
    respx.get(URL).respond(200, text=PAGE)
    backend = FakeBackend()
    result = check_source(URL, llm=lambda u, h: parse_reply(backend.ask("", h)))
    assert result.ok and result.method == SourceMethod.LLM


@respx.mock
def test_check_without_llm_offers_it():
    respx.get(URL).respond(200, text=PAGE)
    result = check_source(URL)
    assert not result.ok and result.llm_could_help


@respx.mock
def test_check_llm_error_is_combined():
    respx.get(URL).respond(200, text=PAGE)

    def failing(url, html):
        raise LlmError("лимит")

    result = check_source(URL, llm=failing)
    assert result.error == "цена не найдена на странице; Claude: лимит"


@respx.mock
def test_check_blocked_page_never_calls_llm():
    respx.get(URL).respond(403)

    def must_not_run(url, html):
        raise AssertionError

    assert not check_source(URL, llm=must_not_run).llm_could_help


@respx.mock
def test_crawl_marks_llm_points(session):
    item = Item(name="Дрель", category=Category(name="Инструмент"))
    session.add(Source(item=item, url=URL, domain="shop.example", method=SourceMethod.LLM))
    session.commit()
    respx.get(URL).respond(200, text=PAGE)
    backend = FakeBackend()
    crawl_all(session, sleep=lambda _: None, llm=Extractor(session, backend))
    point = session.query(PricePoint).one()
    assert point.method == SourceMethod.LLM and point.effective_price == 499000
    assert "4 990" in backend.prompts[0]


def test_cli_parses_reply(tmp_path):
    script = tmp_path / "claude"
    reply = json.dumps({"is_error": False, "result": '{"regular_price": 1}'})
    script.write_text(f"#!/bin/sh\ncat >/dev/null\necho '{reply}'\n")
    script.chmod(0o755)
    assert ClaudeCli(str(script), "haiku").ask("s", "p") == '{"regular_price": 1}'


def test_cli_not_logged_in(tmp_path):
    script = tmp_path / "claude"
    script.write_text("#!/bin/sh\necho 'Invalid API key' >&2\nexit 1\n")
    script.chmod(0o755)
    with pytest.raises(LlmError, match="не JSON"):
        ClaudeCli(str(script), "haiku").ask("s", "p")


def test_cli_missing():
    with pytest.raises(LlmError, match="не установлен"):
        ClaudeCli("/nonexistent/claude", "haiku").ask("s", "p")
