"""Расписание: обходы в заданное время (местное время из настроек).

Работает внутри процесса веб-приложения (APScheduler, фоновый поток).
Расписание берётся из таблицы app_settings и перестраивается при сохранении настроек.
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from tracker.crawl import crawl_all
from tracker.db import SessionLocal
from tracker.settings import get_settings

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None
CRAWL_PREFIX = "crawl-"


def crawl_job() -> None:
    with SessionLocal() as session:
        report = crawl_all(session)
    if report is None:
        log.warning("плановый обход пропущен: предыдущий ещё идёт")


def set_crawl_times(times: list[str]) -> None:
    """Заменить все задания обхода на новые времена «ЧЧ:ММ»."""
    if _scheduler is None:
        return
    for job in _scheduler.get_jobs():
        if job.id.startswith(CRAWL_PREFIX):
            job.remove()
    for moment in times:
        hour, minute = moment.split(":")
        _scheduler.add_job(
            crawl_job,
            # Пояс явно: иначе CronTrigger берёт системный (сервер — не в Москве)
            CronTrigger(hour=int(hour), minute=int(minute), timezone=_scheduler.timezone),
            id=CRAWL_PREFIX + moment,
            coalesce=True,  # проспали несколько запусков — выполнить один раз
            # опоздание до 15 минут (например, из-за перезапуска) — всё равно выполнить
            misfire_grace_time=15 * 60,
            max_instances=1,
        )
    log.info("расписание обходов: %s", ", ".join(times) or "нет")


def start(crawl_times: list[str]) -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone=ZoneInfo(get_settings().timezone))
    _scheduler.start()
    set_crawl_times(crawl_times)


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def next_crawl() -> datetime | None:
    if _scheduler is None:
        return None
    runs = [
        job.next_run_time
        for job in _scheduler.get_jobs()
        if job.id.startswith(CRAWL_PREFIX) and job.next_run_time
    ]
    return min(runs, default=None)
