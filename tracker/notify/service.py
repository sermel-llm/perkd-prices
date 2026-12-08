"""Уведомления: очередь в notification_log, тихие часы, отправка, сводка, обход с оповещением.

Каждое сообщение сначала записывается в журнал (status=pending), потом отправляется.
Так ничего не теряется: в тихие часы сообщение ждёт, при сбое Telegram — повторяется.
"""

import json
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from tracker import llm
from tracker.crawl import CrawlReport, crawl_all
from tracker.models import AppSettings, Item, NotificationLog, NotificationStatus, utcnow
from tracker.notify import messages, telegram
from tracker.rules import EventKind
from tracker.settings import get_settings

log = logging.getLogger(__name__)

# После стольких неудачных попыток сообщение больше не повторяем
MAX_ATTEMPTS = 5


def app_settings(session: Session) -> AppSettings:
    settings = session.get(AppSettings, 1)
    if settings is None:
        settings = AppSettings(id=1)
        session.add(settings)
        session.commit()
    return settings


def local_now() -> datetime:
    return utcnow().astimezone(ZoneInfo(get_settings().timezone))


def is_quiet(now: time, start: str, end: str) -> bool:
    """Попадает ли время в тихие часы; интервал может переходить через полночь (23:00–08:00)."""
    begin, finish = time.fromisoformat(start), time.fromisoformat(end)
    if begin == finish:
        return False
    if begin < finish:
        return begin <= now < finish
    return now >= begin or now < finish


def queue(session: Session, kind: str, message: messages.Message, quiet_ok: bool = False) -> bool:
    """Поставить сообщение в очередь. False — такое уже было (тот же key)."""
    entry = NotificationLog(
        kind=kind,
        key=message.key,
        text=message.text,
        buttons=json.dumps(message.buttons, ensure_ascii=False) if message.buttons else None,
        quiet_ok=quiet_ok,
    )
    session.add(entry)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        log.info("уже отправляли: %s", message.key)
        return False
    return True


def flush(session: Session, now: datetime | None = None) -> int:
    """Отправить всё, что ждёт и что можно отправить сейчас. Возвращает число отправленных."""
    if not telegram.is_configured():
        return 0
    settings = app_settings(session)
    quiet = is_quiet((now or local_now()).time(), settings.quiet_start, settings.quiet_end)
    waiting = session.scalars(
        select(NotificationLog)
        .where(
            NotificationLog.status.in_([NotificationStatus.PENDING, NotificationStatus.FAILED]),
            NotificationLog.attempts < MAX_ATTEMPTS,
        )
        .order_by(NotificationLog.id)
    ).all()
    sent = 0
    for entry in waiting:
        if quiet and not entry.quiet_ok:
            continue
        entry.attempts += 1
        try:
            buttons = [tuple(b) for b in json.loads(entry.buttons)] if entry.buttons else None
            telegram.send_message(entry.text, buttons)
        except telegram.TelegramError as e:
            entry.status, entry.error = NotificationStatus.FAILED, str(e)
            log.warning("не отправлено (%s): %s", entry.kind, e)
        else:
            entry.status, entry.sent_at, entry.error = NotificationStatus.SENT, utcnow(), None
            sent += 1
        session.commit()
    return sent


def notify_report(session: Session, report: CrawlReport) -> None:
    """События обхода → очередь: новый минимум (срочно) и сломанные источники.
    Товары без отслеживания (in_digest=False) в Telegram не пишут."""
    for event in report.events:
        if not event.item.in_digest:
            continue
        if event.kind == EventKind.NEW_ALL_TIME_LOW:
            queue(session, "urgent", messages.urgent_low(event))
        elif event.kind == EventKind.SOURCE_FAILING:
            queue(session, "problem", messages.source_failing(event))


def crawl_and_notify(
    session: Session,
    item_ids: set[int] | None = None,
    scope: str = "всех товаров",
    key: str = "all",
) -> CrawlReport | None:
    """Обход + уведомления. Используют расписание и кнопки «Обновить» (все, категория, товар)."""
    try:
        report = crawl_all(session, item_ids=item_ids, scope=scope, key=key)
    except Exception as e:
        log.exception("обход упал")
        session.rollback()
        queue(session, "problem", messages.crawl_failed(f"{type(e).__name__}: {e}", utcnow()))
        flush(session)
        return None
    if report is None:
        return None
    if item_ids is None and report.checked and report.failed == report.checked:
        reason = "ни один источник не ответил — возможно, нет интернета на сервере"
        queue(session, "problem", messages.crawl_failed(reason, report.started_at))
    notify_report(session, report)
    flush(session)
    return report


def check_claude_token(session: Session) -> None:
    """За 30 дней до конца срока токена Claude — напоминание раз в неделю (вместе со сводкой)."""
    expires = llm.token_expires()
    if expires and expires[1] <= 30:
        queue(session, "problem", messages.claude_token_expiring(*expires))


def send_digest(session: Session) -> bool:
    """Сводка по товарам, отмеченным «в сводке». Отправляется и в тихие часы."""
    settings = app_settings(session)
    items = session.scalars(
        select(Item)
        .where(Item.archived.is_(False), Item.in_digest.is_(True))
        .options(selectinload(Item.sources), selectinload(Item.category))
        .order_by(Item.category_id, Item.id)
    ).all()
    now = local_now()
    message = messages.digest(
        list(items),
        utcnow(),
        local_date=f"{now:%d.%m}",
        only_changes=settings.digest_only_changes,
        heartbeat=settings.heartbeat,
        perkd_url=get_settings().perkd_url,
        public_url=get_settings().public_url,
    )
    check_claude_token(session)
    if message is None:
        flush(session)
        return False
    queued = queue(session, "digest", message, quiet_ok=True)
    flush(session)
    return queued
