"""Расписание: обходы и сводки в заданное время (местное время из настроек).

Работает внутри процесса веб-приложения (APScheduler, фоновый поток).
Расписание берётся из таблицы app_settings и перестраивается при сохранении настроек.
Плюс каждые 5 минут — досылка отложенных сообщений (после тихих часов, после сбоев сети).
"""

import logging
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from tracker.backup import run_backup
from tracker.db import SessionLocal
from tracker.notify import service, telegram
from tracker.notify.messages import Message
from tracker.settings import get_settings

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
CRAWL_PREFIX = "crawl-"
DIGEST_PREFIX = "digest-"


def crawl_job() -> None:
    with SessionLocal() as session:
        if service.crawl_and_notify(session) is None:
            log.warning("плановый обход не выполнен (идёт другой или упал)")


def digest_job() -> None:
    with SessionLocal() as session:
        service.send_digest(session)


def backup_job() -> None:
    """Ежедневная копия; о сбое — сообщение в Telegram (через общую очередь)."""
    try:
        run_backup()
    except Exception as e:
        log.exception("резервная копия не сделана")
        text = f"❌ <b>Резервная копия не сделана</b>\n{telegram.escape(str(e))}"
        key = f"backup-failed:{datetime.now():%Y-%m-%d}"
        with SessionLocal() as session:
            service.queue(session, "problem", Message(text, [], key=key))
            service.flush(session)


def flush_job() -> None:
    with SessionLocal() as session:
        service.flush(session)


def _replace_jobs(prefix: str, func: Callable[[], None], times: list[str]) -> None:
    for job in _scheduler.get_jobs():
        if job.id.startswith(prefix):
            job.remove()
    for moment in times:
        hour, minute = moment.split(":")
        _scheduler.add_job(
            func,
            # Пояс явно: иначе CronTrigger берёт системный (сервер — не в Москве)
            CronTrigger(hour=int(hour), minute=int(minute), timezone=_scheduler.timezone),
            id=prefix + moment,
            coalesce=True,  # проспали несколько запусков — выполнить один раз
            # опоздание до 15 минут (например, из-за перезапуска) — всё равно выполнить
            misfire_grace_time=15 * 60,
            max_instances=1,
        )


def set_times(crawl_times: list[str], digest_times: list[str]) -> None:
    """Заменить задания обходов и сводок на новые времена «ЧЧ:ММ»."""
    if _scheduler is None:
        return
    _replace_jobs(CRAWL_PREFIX, crawl_job, crawl_times)
    _replace_jobs(DIGEST_PREFIX, digest_job, digest_times)
    log.info("расписание: обходы %s; сводки %s", ", ".join(crawl_times), ", ".join(digest_times))


def start(crawl_times: list[str], digest_times: list[str]) -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone=ZoneInfo(get_settings().timezone))
    _scheduler.start()
    _scheduler.add_job(flush_job, IntervalTrigger(minutes=5), id="flush", max_instances=1)
    _scheduler.add_job(
        backup_job,
        CronTrigger(hour=3, minute=30, timezone=_scheduler.timezone),  # ночью, вне обходов
        id="backup",
        coalesce=True,
        misfire_grace_time=6 * 3600,
        max_instances=1,
    )
    set_times(crawl_times, digest_times)


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def _next(prefix: str) -> datetime | None:
    if _scheduler is None:
        return None
    runs = [
        job.next_run_time
        for job in _scheduler.get_jobs()
        if job.id.startswith(prefix) and job.next_run_time
    ]
    return min(runs, default=None)


def next_crawl() -> datetime | None:
    return _next(CRAWL_PREFIX)


def next_digest() -> datetime | None:
    return _next(DIGEST_PREFIX)
