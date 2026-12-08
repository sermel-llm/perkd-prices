"""Обход: проверить источники и записать результат в историю цен."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracker.check import LlmExtract, check_source
from tracker.fetch import HEADERS
from tracker.llm import Extractor
from tracker.models import CrawlRun, PricePoint, Source, utcnow
from tracker.rules import Event, is_suspicious, item_events

log = logging.getLogger(__name__)

# Пауза между запросами к одному магазину, секунды: не нагружаем сайты
DOMAIN_DELAY = 2.0

# Только один обход одновременно (кнопка «обойти сейчас» + расписание)
_lock = threading.Lock()


@dataclass
class CrawlReport:
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    checked: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)


@dataclass
class Progress:
    """Ход текущего обхода для полосы прогресса: done из total источников."""

    total: int = 0
    done: int = 0
    scope: str = ""  # «всех товаров», «категории …», «товара …» — после «Обновление цен для»
    key: str = "all"  # какая кнопка запустила: all, category:<id>, item:<id>
    retrying: bool = False  # ждём повторной попытки (капча, пустая страница)
    finished_at: float | None = None  # time.monotonic() конца обхода
    failed: int = 0  # источников с ошибкой после повторных попыток


progress = Progress()


# Итог последнего обхода в памяти; для страниц — latest_run() из базы
last_report: CrawlReport | None = None


def latest_run(session: Session) -> CrawlRun | None:
    """Последний завершённый обход — сохраняется в базе и переживает перезапуск."""
    return session.scalars(select(CrawlRun).order_by(CrawlRun.finished_at.desc()).limit(1)).first()


def _previous_point(source: Source) -> PricePoint | None:
    """Последняя удачная точка источника, включая подозрительные."""
    points = [p for p in source.prices if p.error is None and p.effective_price]
    return max(points, key=lambda p: p.checked_at, default=None)


RETRY_DELAY = 60  # секунд до повторной попытки
TRANSIENT_ERRORS = ("капча", "цена не найдена")


def is_transient(error: str | None) -> bool:
    """Ошибка, которая часто проходит сама: капча или страница без цены."""
    return bool(error) and any(marker in error for marker in TRANSIENT_ERRORS)


def crawl_source(
    session: Session,
    source: Source,
    client: httpx.Client | None = None,
    llm: LlmExtract | None = None,
    retry: bool = False,
) -> bool:
    """Проверить один источник: точка цены или ошибки + счётчики источника. Без commit.

    llm — Claude: для источников method=llm и когда парсер не нашёл цену.
    """
    result = check_source(source.url, client, llm, source.method)
    now = utcnow()
    if result.ok:
        price = result.price
        previous = _previous_point(source)
        suspicious = previous is not None and is_suspicious(
            previous.effective_price, price.effective_price
        )
        if previous is not None and previous.suspicious and not suspicious:
            previous.suspicious = False  # две проверки подряд согласны: скачок настоящий
        session.add(
            PricePoint(
                source=source,
                checked_at=now,
                regular_price=price.regular_price,
                sale_price=price.sale_price,
                effective_price=price.effective_price,
                availability=price.availability,
                method=result.method,
                suspicious=suspicious,
            )
        )
        source.fail_streak = 0
        source.last_error = None
        source.last_success_at = now
        if source.item.baseline_price is None:  # товар из импорта: первая цена — базовая
            source.item.baseline_price = price.effective_price
    else:
        session.add(
            PricePoint(source=source, checked_at=now, error=result.error, method=result.method)
        )
        if not retry:  # повторная попытка того же обхода — не новая неудача
            source.fail_streak += 1
        source.last_error = result.error
    return result.ok


def crawl_all(
    session: Session,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    llm: LlmExtract | None = None,
    item_ids: set[int] | None = None,
    scope: str = "всех товаров",
    key: str = "all",
) -> CrawlReport | None:
    """Обойти включённые источники неархивных товаров. None — обход уже идёт.

    item_ids — только эти товары (кнопки «Обновить» у товара и категории): итог такого
    обхода не сохраняется как «последний обход», он не заменяет плановый.
    """
    if not _lock.acquire(blocking=False):
        return None
    global progress
    progress = Progress(scope=scope, key=key)
    own = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    report = CrawlReport()
    if llm is None:
        extractor = Extractor(session)
        llm = extractor if extractor.available else None
    last_hit: dict[str, float] = {}
    retry: list[Source] = []
    try:
        sources = session.scalars(
            select(Source).where(Source.enabled.is_(True)).order_by(Source.domain, Source.id)
        ).all()
        sources = [
            s
            for s in sources
            if not s.item.archived and (item_ids is None or s.item_id in item_ids)
        ]
        progress.total = len(sources)
        for source in sources:
            wait = last_hit.get(source.domain, 0) + DOMAIN_DELAY - time.monotonic()
            if wait > 0:
                sleep(wait)
            # Каждый источник — как первый визит: cookies прошлых страниц сайта
            # (germantools) подменяют цену в разметке на чужую
            client.cookies.clear()
            ok = crawl_source(session, source, client, llm)
            last_hit[source.domain] = time.monotonic()
            report.checked += 1
            progress.done += 1
            if not ok:
                if is_transient(source.last_error):
                    retry.append(source)
                else:
                    report.failed += 1
                    report.errors.append(f"{source.domain}: {source.last_error}")
            session.commit()  # сохраняем по одному: сбой посреди обхода не теряет остальное

        # Капча или пустая страница часто бывают разовыми: одна повторная попытка
        # не раньше чем через минуту после первой (обычная пауза, не обход защиты)
        progress.retrying = bool(retry)
        for source in retry:
            wait = last_hit.get(source.domain, 0) + RETRY_DELAY - time.monotonic()
            if wait > 0:
                sleep(wait)
            # Claude уже пробовал в первой попытке — повтор только парсером
            client.cookies.clear()
            ok = crawl_source(session, source, client, None, retry=True)
            last_hit[source.domain] = time.monotonic()
            if not ok:
                report.failed += 1
                report.errors.append(f"{source.domain}: {source.last_error}")
            else:
                log.info("%s: цена получена со второй попытки", source.domain)
            session.commit()

        items = {source.item for source in sources}
        for item in sorted(items, key=lambda i: i.id):
            try:
                report.events.extend(item_events(item, report.started_at))
            except Exception:  # ошибка в правилах не должна терять итог обхода
                log.exception("правила для «%s» не сработали", item.name)
                report.errors.append(f"{item.name}: ошибка при расчёте событий (см. журнал)")
        report.finished_at = utcnow()
        global last_report
        last_report = report
        if item_ids is not None:
            session.commit()
            log.info("обход (%s): проверено %d, ошибок %d", scope, report.checked, report.failed)
            return report
        session.add(
            CrawlRun(
                started_at=report.started_at,
                finished_at=report.finished_at,
                checked=report.checked,
                failed=report.failed,
                errors=report.errors,
                events=[{"text": e.describe(), "urgent": e.kind.urgent} for e in report.events],
            )
        )
        session.commit()
        for event in report.events:
            log.info("событие: %s", event.describe())
        log.info("обход: проверено %d, ошибок %d", report.checked, report.failed)
    finally:
        progress.failed = report.failed
        progress.finished_at = time.monotonic()
        if own:
            client.close()
        _lock.release()
    return report


def is_running() -> bool:
    return _lock.locked()
