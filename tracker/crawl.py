"""Обход: проверить источники и записать результат в историю цен."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracker.check import check_source
from tracker.fetch import HEADERS
from tracker.models import PricePoint, Source, utcnow

# Пауза между запросами к одному магазину, секунды: не нагружаем сайты
DOMAIN_DELAY = 2.0

# Только один обход одновременно (кнопка «обойти сейчас» + расписание)
_lock = threading.Lock()


@dataclass
class CrawlReport:
    checked: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


def crawl_source(session: Session, source: Source, client: httpx.Client | None = None) -> bool:
    """Проверить один источник: точка цены или ошибки + счётчики источника. Без commit."""
    result = check_source(source.url, client)
    now = utcnow()
    if result.ok:
        price = result.price
        session.add(
            PricePoint(
                source=source,
                checked_at=now,
                regular_price=price.regular_price,
                sale_price=price.sale_price,
                effective_price=price.effective_price,
                availability=price.availability,
            )
        )
        source.fail_streak = 0
        source.last_error = None
        source.last_success_at = now
        if source.item.baseline_price is None:  # товар из импорта: первая цена — базовая
            source.item.baseline_price = price.effective_price
    else:
        session.add(PricePoint(source=source, checked_at=now, error=result.error))
        source.fail_streak += 1
        source.last_error = result.error
    return result.ok


def crawl_all(
    session: Session,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> CrawlReport | None:
    """Обойти все включённые источники неархивных товаров. None — обход уже идёт."""
    if not _lock.acquire(blocking=False):
        return None
    own = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    report = CrawlReport()
    last_hit: dict[str, float] = {}
    try:
        sources = session.scalars(
            select(Source).where(Source.enabled.is_(True)).order_by(Source.domain, Source.id)
        ).all()
        for source in sources:
            if source.item.archived:
                continue
            wait = last_hit.get(source.domain, 0) + DOMAIN_DELAY - time.monotonic()
            if wait > 0:
                sleep(wait)
            ok = crawl_source(session, source, client)
            last_hit[source.domain] = time.monotonic()
            report.checked += 1
            if not ok:
                report.failed += 1
                report.errors.append(f"{source.domain}: {source.last_error}")
            session.commit()  # сохраняем по одному: сбой посреди обхода не теряет остальное
    finally:
        if own:
            client.close()
        _lock.release()
    return report


def is_running() -> bool:
    return _lock.locked()
