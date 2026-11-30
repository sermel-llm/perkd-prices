"""Экспорт и импорт списка товаров в TOML: резервная копия и перенос между установками.

Формат (цены — в рублях, порог — «25000» в рублях или «10%» от базовой цены):

    [[item]]
    name = "SSD Samsung 9100 Pro 1TB"
    category = "Накопители"
    baseline = 26634
    threshold = "10%"
    in_digest = true
    sources = ["https://www.kns.ru/product/..."]

История цен сюда не входит: она живёт в БД и в ночном бэкапе.
"""

import tomllib
from dataclasses import dataclass, field
from urllib.parse import urlparse

import tomli_w
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tracker.models import Category, Item, Source, ThresholdType
from tracker.parsers.base import parse_price
from tracker.urls import clean_url, domain_of


def _format_threshold(item: Item) -> str | None:
    if item.threshold_type is None or item.threshold_value is None:
        return None
    if item.threshold_type == ThresholdType.RUB:
        return f"{item.threshold_value / 100:g}"
    return f"{item.threshold_value / 100:g}%"


def export_items(session: Session) -> str:
    items = session.scalars(
        select(Item)
        .where(Item.archived.is_(False))
        .options(selectinload(Item.category), selectinload(Item.sources))
        .order_by(Item.id)
    ).all()
    entries = []
    for item in items:
        entry = {"name": item.name, "category": item.category.name}
        if item.baseline_price:
            rub, kop = divmod(item.baseline_price, 100)
            entry["baseline"] = rub if kop == 0 else item.baseline_price / 100  # 26634, не 26634.0
        if threshold := _format_threshold(item):
            entry["threshold"] = threshold
        entry["in_digest"] = item.in_digest
        entry["sources"] = [s.url for s in sorted(item.sources, key=lambda s: s.id)]
        entries.append(entry)
    return tomli_w.dumps({"item": entries})


def parse_threshold_text(text: str) -> tuple[ThresholdType, int]:
    """«10%» → (percent, 1000); «25 000» → (rub, 2500000). ValueError при ошибке."""
    text = str(text).strip()
    if text.endswith("%"):
        percent = float(text[:-1].replace(",", "."))
        if not 0 < percent < 100:
            raise ValueError(f"порог «{text}»: процент должен быть от 0 до 100")
        return ThresholdType.PERCENT, round(percent * 100)
    amount = parse_price(text)
    if not amount:
        raise ValueError(f"порог «{text}»: ожидается цена в рублях или процент, например 10%")
    return ThresholdType.RUB, amount


@dataclass
class ImportReport:
    items_created: int = 0
    items_updated: int = 0
    items_moved: int = 0
    sources_added: int = 0
    warnings: list[str] = field(default_factory=list)


def import_items(session: Session, text: str) -> ImportReport:
    """Добавляет новые товары и источники, обновляет порог у существующих.

    Ничего не удаляет. Товар ищется по паре «категория + название»; если в этой
    категории его нет, но товар с таким названием ровно один — он переносится
    в категорию из файла (так файл позволяет переименовать категорию).
    Ошибка формата — ValueError, и в БД ничего не меняется.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"файл не похож на TOML: {e}") from e
    entries = data.get("item")
    if not isinstance(entries, list):
        raise ValueError("в файле нет списка [[item]]")

    report = ImportReport()
    categories = {c.name: c for c in session.scalars(select(Category))}
    known_urls = {
        row.url: row.item_id for row in session.execute(select(Source.url, Source.item_id))
    }

    for number, entry in enumerate(entries, start=1):
        name = str(entry.get("name", "")).strip()
        category_name = str(entry.get("category", "")).strip()
        if not name or not category_name:
            raise ValueError(f"товар №{number}: нужны name и category")

        category = categories.get(category_name)
        if category is None:
            category = categories[category_name] = Category(name=category_name)
            session.add(category)
        same_name = session.scalars(select(Item).where(Item.name == name)).all()
        item = next((i for i in same_name if i.category is category), None)
        if item is None and len(same_name) == 1:
            item = same_name[0]
            item.category = category
            report.items_moved += 1
        elif item is None:
            item = Item(name=name, category=category)
            session.add(item)
            report.items_created += 1
        else:
            report.items_updated += 1

        if "baseline" in entry and item.baseline_price is None:
            item.baseline_price = parse_price(entry["baseline"])
        if "threshold" in entry:
            item.threshold_type, item.threshold_value = parse_threshold_text(entry["threshold"])
        if "in_digest" in entry:
            item.in_digest = bool(entry["in_digest"])

        for url in entry.get("sources", []):
            url = clean_url(str(url))
            if urlparse(url).scheme not in ("http", "https"):
                report.warnings.append(f"{name}: пропущена ссылка «{url}» (нужен http/https)")
                continue
            if url in known_urls:
                if known_urls[url] != item.id:
                    report.warnings.append(f"{name}: ссылка уже есть у другого товара — {url}")
                continue
            session.add(Source(item=item, url=url, domain=domain_of(url)))
            session.flush()  # чтобы у нового товара появился id
            known_urls[url] = item.id
            report.sources_added += 1

    session.commit()
    return report
