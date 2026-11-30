from datetime import datetime

import pytest

from tracker import scheduler


@pytest.fixture
def running():
    scheduler.start(["08:00", "20:00"], ["20:30"])
    yield
    scheduler.shutdown()


def test_jobs_follow_settings(running):
    ids = sorted(job.id for job in scheduler._scheduler.get_jobs())
    assert ids == ["backup", "crawl-08:00", "crawl-20:00", "digest-20:30", "flush"]
    scheduler.set_times(["09:30"], ["21:00"])
    ids = sorted(job.id for job in scheduler._scheduler.get_jobs())
    assert ids == ["backup", "crawl-09:30", "digest-21:00", "flush"]
    assert scheduler.next_digest().hour == 21
    nxt = scheduler.next_crawl()
    assert isinstance(nxt, datetime)
    assert (nxt.hour, nxt.minute, str(nxt.tzinfo)) == (9, 30, "Europe/Moscow")


def test_not_running_is_harmless():
    scheduler.set_times(["09:30"], [])
    assert scheduler.next_crawl() is None
