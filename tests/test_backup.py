import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta

import pyrage
import pytest
from fastapi.testclient import TestClient
from pyrage import x25519

from tracker.backup import REPO_FILE, BackupError, run_backup
from tracker.settings import Settings, get_settings

IDENTITY = x25519.Identity.generate()
RECIPIENT = str(IDENTITY.to_public())
T0 = datetime(2026, 12, 1, 0, 30, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "data" / "tracker.db"
    path.parent.mkdir()
    with sqlite3.connect(path) as conn:
        conn.execute("create table item (name text)")
        conn.execute("insert into item values ('SSD')")
    return path


def settings_for(db, **kwargs):
    return Settings(_env_file=None, database_path=db, **kwargs)


def rows(path):
    with sqlite3.connect(path) as conn:
        return conn.execute("select name from item").fetchall()


def test_plain_backup_is_a_working_database(db):
    path = run_backup(settings_for(db), now=T0)
    assert path.name == "tracker-20261201-003000.db"
    assert path.parent == db.parent / "backups"
    assert rows(path) == [("SSD",)]


def test_encrypted_backup_decrypts_to_the_database(db, tmp_path):
    path = run_backup(settings_for(db, backup_age_recipient=RECIPIENT), now=T0)
    assert path.suffix == ".age"
    assert not path.with_suffix("").exists()  # открытая копия не остаётся
    restored = tmp_path / "restored.db"
    restored.write_bytes(pyrage.decrypt(path.read_bytes(), [IDENTITY]))
    assert rows(restored) == [("SSD",)]


def test_prune_keeps_newest_and_ignores_pre_start_copies(db):
    settings = settings_for(db, backup_keep=3)
    (settings.backup_dir).mkdir()
    pre_start = settings.backup_dir / "pre-start-20261130T000000Z.db"
    pre_start.write_bytes(b"x")
    for day in range(5):
        run_backup(settings, now=T0 + timedelta(days=day))
    names = sorted(p.name for p in settings.backup_dir.glob("tracker-*"))
    assert names == [
        "tracker-20261203-003000.db",
        "tracker-20261204-003000.db",
        "tracker-20261205-003000.db",
    ]
    assert pre_start.exists()


def test_bad_recipient(db):
    with pytest.raises(BackupError, match="не публичный ключ age"):
        run_backup(settings_for(db, backup_age_recipient="age1wrong"))


def test_git_requires_encryption(db, tmp_path):
    with pytest.raises(BackupError, match="только с шифрованием"):
        run_backup(settings_for(db, backup_git_remote=str(tmp_path / "remote.git")))


def test_push_to_git(db, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    settings = settings_for(db, backup_age_recipient=RECIPIENT, backup_git_remote=str(remote))

    run_backup(settings, now=T0)
    with sqlite3.connect(db) as conn:
        conn.execute("insert into item values ('Память')")
    run_backup(settings, now=T0 + timedelta(days=1))

    log = subprocess.run(
        ["git", "--git-dir", str(remote), "log", "--format=%s"], capture_output=True, text=True
    ).stdout.split()
    assert log.count("backup") == 2
    blob = subprocess.run(
        ["git", "--git-dir", str(remote), "show", f"HEAD:{REPO_FILE}"], capture_output=True
    ).stdout
    restored = tmp_path / "restored.db"
    restored.write_bytes(pyrage.decrypt(blob, [IDENTITY]))
    assert rows(restored) == [("SSD",), ("Память",)]


def test_missing_database(tmp_path):
    with pytest.raises(BackupError, match="нет базы"):
        run_backup(settings_for(tmp_path / "nope.db"))


def test_backup_now_button(db, monkeypatch):
    from tracker.app import app

    monkeypatch.setenv("TRACKER_DATABASE_PATH", str(db))
    get_settings.cache_clear()
    page = TestClient(app).post("/settings/backup-now").text
    assert "Копия сделана: tracker-" in page
    assert "Копии не шифруются" in page
