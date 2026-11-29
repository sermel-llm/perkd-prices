import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tracker.db import Base, make_engine
from tracker.models import Availability, Category, Item, PricePoint, Source, ThresholdType


@pytest.fixture
def session():
    # База в памяти: создаётся для каждого теста заново и исчезает после него
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def test_item_with_source_and_price(session):
    category = Category(name="Комплектующие ПК")
    item = Item(name="Crucial CT16G56C46S5", category=category, baseline_price=3356400)
    source = Source(item=item, url="https://www.nix.ru/x.html", domain="nix.ru")
    source.prices.append(
        PricePoint(
            regular_price=3356400,
            effective_price=3356400,
            availability=Availability.IN_STOCK,
        )
    )
    session.add(category)
    session.commit()

    saved = session.scalars(select(Item)).one()
    assert saved.category.name == "Комплектующие ПК"
    assert saved.sources[0].prices[0].effective_price == 3356400
    assert saved.in_digest is True
    assert saved.sources[0].method == "parser"


def test_deleting_item_removes_sources_and_prices(session):
    item = Item(name="SSD", category=Category(name="ПК"))
    source = Source(item=item, url="https://example.ru/ssd", domain="example.ru")
    source.prices.append(PricePoint(regular_price=100))
    session.add(item)
    session.commit()

    session.delete(item)
    session.commit()

    assert session.scalars(select(Source)).all() == []
    assert session.scalars(select(PricePoint)).all() == []


def test_enums_are_stored_as_lowercase_values(session):
    item = Item(name="SSD", category=Category(name="ПК"), threshold_type=ThresholdType.PERCENT)
    Source(item=item, url="https://example.ru/ssd", domain="example.ru")
    session.add(item)
    session.commit()

    # Читаем «сырые» данные из таблицы, в обход моделей
    stored_threshold = session.execute(text("select threshold_type from item")).scalar_one()
    stored_method = session.execute(text("select method from source")).scalar_one()

    assert stored_threshold == "percent"
    assert stored_method == "parser"
