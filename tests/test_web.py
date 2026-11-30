import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from tracker.app import app, get_session
from tracker.db import Base, make_engine
from tracker.models import Category, Item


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
