import tomllib

import pytest
from sqlalchemy.orm import Session

from tracker.db import Base, make_engine
from tracker.models import Category, Item, Source, ThresholdType
from tracker.toml_io import export_items, import_items, parse_threshold_text

KNS = "https://www.kns.ru/product/ssd/"
NIX = "https://www.nix.ru/autocatalog/ssd.html"


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def add_ssd(session):
    item = Item(
        name="SSD",
        category=Category(name="Накопители"),
        baseline_price=2663400,
        threshold_type=ThresholdType.PERCENT,
        threshold_value=750,
    )
    session.add(Source(item=item, url=KNS, domain="kns.ru"))
    session.commit()


def test_export(session):
    add_ssd(session)
    data = tomllib.loads(export_items(session))
    assert data["item"] == [
        {
            "name": "SSD",
            "category": "Накопители",
            "baseline": 26634,
            "threshold": "7.5%",
            "in_digest": True,
            "sources": [KNS],
        }
    ]


def test_roundtrip_into_empty_db(session):
    add_ssd(session)
    text = export_items(session)
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as other:
        report = import_items(other, text)
        assert (report.items_created, report.sources_added) == (1, 1)
        item = other.query(Item).one()
        assert item.baseline_price == 2663400
        assert (item.threshold_type, item.threshold_value) == (ThresholdType.PERCENT, 750)
        assert export_items(other) == text


def test_import_updates_existing_and_adds_sources(session):
    add_ssd(session)
    text = f"""
[[item]]
name = "SSD"
category = "Накопители"
threshold = "25 000"
sources = ["{KNS}", "{NIX}", "ftp://bad"]

[[item]]
name = "Память"
category = "Память"
sources = ["{KNS}"]
"""
    report = import_items(session, text)
    assert (report.items_created, report.items_updated, report.sources_added) == (1, 1, 1)
    assert len(report.warnings) == 2  # ftp и ссылка, занятая другим товаром
    ssd = session.query(Item).filter_by(name="SSD").one()
    assert (ssd.threshold_type, ssd.threshold_value) == (ThresholdType.RUB, 2500000)
    assert sorted(s.url for s in ssd.sources) == sorted([KNS, NIX])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("это не toml [[", "не похож на TOML"),
        ("title = 'x'", "нет списка"),
        ('[[item]]\nname = "A"', "нужны name и category"),
        ('[[item]]\nname = "A"\ncategory = "B"\nthreshold = "150%"', "от 0 до 100"),
    ],
)
def test_import_errors(session, text, message):
    with pytest.raises(ValueError, match=message):
        import_items(session, text)


def test_parse_threshold_text():
    assert parse_threshold_text("10%") == (ThresholdType.PERCENT, 1000)
    assert parse_threshold_text("7,5%") == (ThresholdType.PERCENT, 750)
    assert parse_threshold_text("25000") == (ThresholdType.RUB, 2500000)


def test_import_moves_item_to_new_category(session):
    add_ssd(session)
    text = f"""
[[item]]
name = "SSD"
category = "Комплектующие ПК"
sources = ["{KNS}", "{NIX}?utm_source=google"]
"""
    report = import_items(session, text)
    assert (report.items_created, report.items_moved, report.sources_added) == (0, 1, 1)
    assert report.warnings == []
    item = session.query(Item).one()
    assert item.category.name == "Комплектующие ПК"
    assert sorted(s.url for s in item.sources) == sorted([KNS, NIX])


def test_import_does_not_move_when_name_is_ambiguous(session):
    add_ssd(session)
    session.add(Item(name="SSD", category=Category(name="Ноутбуки")))
    session.commit()
    report = import_items(session, '[[item]]\nname = "SSD"\ncategory = "Третья"')
    assert (report.items_created, report.items_moved) == (1, 0)
