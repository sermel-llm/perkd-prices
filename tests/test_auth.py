import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from tracker import auth
from tracker.app import app, get_session
from tracker.db import Base, make_engine
from tracker.settings import get_settings

PASSWORD = "correct horse battery"
HASH = auth.hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def temp_db(tmp_path):
    """Своя БД на каждый тест: тесты входа не должны трогать настоящую data/tracker.db."""
    engine = make_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        with TestSession() as session:
            yield session

    app.dependency_overrides[get_session] = override
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def locked(monkeypatch):
    monkeypatch.setenv("TRACKER_PASSWORD_HASH", HASH)
    get_settings.cache_clear()
    auth.reset_failures()
    yield TestClient(app)
    auth.reset_failures()


def login(client, password=PASSWORD, next="/"):
    return client.post("/login", data={"password": password, "next": next}, follow_redirects=False)


def test_pages_require_login_but_health_does_not(locked):
    response = locked.get("/settings", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/settings"
    assert locked.get("/health").status_code == 200
    assert locked.get("/static/chart.umd.min.js").status_code == 200
    # и POST тоже (без входа обход не запустится)
    assert locked.post("/crawl", follow_redirects=False).headers["location"].startswith("/login")


def test_login_and_logout(locked):
    response = login(locked, next="/settings")
    assert response.status_code == 303 and response.headers["location"] == "/settings"
    page = locked.get("/settings")
    assert page.status_code == 200 and "Выйти" in page.text
    locked.post("/logout")
    assert locked.get("/", follow_redirects=False).status_code == 303


def test_wrong_password(locked):
    response = login(locked, "wrong")
    assert response.status_code == 401
    assert "Неверный пароль" in response.text


def test_rate_limit_after_five_failures(locked):
    for _ in range(5):
        login(locked, "wrong")
    response = login(locked)  # даже верный пароль — уже заблокировано
    assert response.status_code == 429
    assert "Подождите 15 минут" in response.text


def test_rate_limit_window_expires():
    auth.reset_failures()
    for _ in range(5):
        auth.record_failure("1.2.3.4", now=1000.0)
    assert auth.too_many_failures("1.2.3.4", now=1000.0 + 60)
    assert not auth.too_many_failures("1.2.3.4", now=1000.0 + 15 * 60 + 1)


def test_open_redirect_blocked(locked):
    response = login(locked, next="//evil.example/")
    assert response.headers["location"] == "/"


def test_foreign_origin_post_rejected(locked):
    login(locked)
    data = {"name": "Новая"}
    response = locked.post("/categories", data=data, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    same = {"Origin": "http://testserver"}
    ok = locked.post("/categories", data=data, headers=same, follow_redirects=False)
    assert ok.status_code == 303


def test_dev_without_password_is_open_with_warning():
    client = TestClient(app)
    page = client.get("/settings")
    assert page.status_code == 200
    assert "Пароль не задан" in page.text


def test_prod_without_password_is_closed(monkeypatch):
    monkeypatch.setenv("TRACKER_ENV", "prod")
    get_settings.cache_clear()
    client = TestClient(app)
    assert client.get("/", follow_redirects=False).status_code == 303
    assert login(client, "anything").status_code == 401  # пароля нет — войти нельзя
    assert "Вход не настроен" in client.get("/login").text


def test_proxy_mode_trusts_shared_login(monkeypatch):
    monkeypatch.setenv("TRACKER_AUTH", "proxy")
    monkeypatch.setenv("TRACKER_PASSWORD_HASH", HASH)
    get_settings.cache_clear()
    assert TestClient(app).get("/settings").status_code == 200


def test_hash_password_cli(monkeypatch, capsys):
    from tracker import cli

    answers = iter([PASSWORD, PASSWORD])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(answers))
    assert cli.cmd_hash_password() == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith("TRACKER_PASSWORD_HASH='$argon2id$") and line.endswith("'")
    hashed = line.split("=", 1)[1].strip("'")
    assert auth._hasher.verify(hashed, PASSWORD)


def test_hash_password_cli_rejects_short(monkeypatch):
    from tracker import cli

    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "short")
    assert cli.cmd_hash_password() == 1
