import logging
import re
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware

import tracker.backup as backup_module
import tracker.crawl as crawl_module
from tracker import __version__, auth, images, llm, scheduler
from tracker.backup import BackupError, run_backup
from tracker.check import check_source
from tracker.crawl import is_running as is_crawl_running
from tracker.db import SessionLocal
from tracker.llm import Extractor
from tracker.models import (
    AppSettings,
    Availability,
    Category,
    Item,
    ItemImage,
    NotificationLog,
    PricePoint,
    Source,
    SourceMethod,
    ThresholdType,
    utcnow,
)
from tracker.notify import service as notify_service
from tracker.notify import telegram
from tracker.parsers.base import parse_price
from tracker.pricing import (
    all_time_low,
    best_price,
    chart_data,
    last_known_point,
    latest_point,
    manual_point_today,
    threshold_price,
)
from tracker.rules import previous_price
from tracker.settings import get_settings
from tracker.toml_io import export_items, import_items
from tracker.urls import clean_url, domain_of

BASE_DIR = Path(__file__).parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Запуск и остановка планировщика вместе с веб-приложением."""
    if get_settings().scheduler_enabled:
        with SessionLocal() as session:
            app_settings = get_app_settings(session)
            scheduler.start(
                parse_times(app_settings.crawl_times) or [],
                parse_times(app_settings.digest_times) or [],
            )
    yield
    scheduler.shutdown()


app = FastAPI(title="Price tracker", lifespan=lifespan)
templates = Jinja2Templates(directory=BASE_DIR / "templates")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
# Порядок важен: добавленный позже middleware — внешний. Сессия должна быть готова до guard.
app.middleware("http")(auth.guard)
app.add_middleware(
    SessionMiddleware,
    secret_key=auth.session_secret(),
    session_cookie="tracker_session",
    max_age=30 * 24 * 3600,  # 30 дней
    same_site="lax",
    https_only=get_settings().cookie_secure,
)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    """Браузеры и Telegram ищут иконку в корне сайта."""
    return FileResponse(BASE_DIR / "static" / "favicon.ico")


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, session: SessionDep, crawl: str = ""):
    categories = session.scalars(
        select(Category)
        .options(
            selectinload(Category.items).selectinload(Item.sources),
            selectinload(Category.items).selectinload(Item.image),
        )
        .order_by(Category.name)
    ).all()
    context = {"categories": categories, "crawl_started": crawl == "started"}
    context["crawl_running"] = is_crawl_running()
    context["report"] = crawl_module.latest_run(session)
    context["next_crawl"] = scheduler.next_crawl()
    context["next_digest"] = scheduler.next_digest()
    items = [i for c in categories for i in c.items if not i.archived]
    sources = [s for i in items for s in i.sources]
    below = 0
    for item in items:
        best, limit = best_price(item), threshold_price(item)
        below += bool(best and limit and best.price <= limit)
    context["stats"] = {
        "items": len(items),
        "sources": len(sources),
        "shops": len({s.domain for s in sources}),
        "with_threshold": sum(1 for i in items if threshold_price(i)),
        "below": below,
        "errors": sum(1 for s in sources if s.last_error),
    }
    context["journal"] = recent_notifications(session, 8)
    return templates.TemplateResponse(request, "index.html", context)


def journal_text(row: NotificationLog) -> str:
    """Сообщение Telegram → одна строка: без HTML и эмодзи в начале; у сводки — заголовок."""
    lines = [
        re.sub(r"^\W+", "", Markup(line).striptags()).strip()
        for line in row.text.split("\n")
        if line.strip()
    ]
    # Шапка «perkd / price-tracker» есть у каждого сообщения — в журнале она не нужна
    lines = [line for line in lines if line and line != "perkd / price-tracker"]
    take = 1 if row.kind == "digest" else 2
    return " · ".join(lines[:take])[:160]


def recent_notifications(session: Session, limit: int) -> list[dict]:
    """Последние сообщения из очереди Telegram — для журнала и страницы «События»."""
    rows = session.scalars(
        select(NotificationLog).order_by(NotificationLog.created_at.desc()).limit(limit)
    ).all()
    return [
        {
            "at": row.sent_at or row.created_at,
            "kind": row.kind,
            "status": row.status,
            # Текст для Telegram с HTML-разметкой → первая строка без тегов
            "text": journal_text(row),
            "error": row.error,
        }
        for row in rows
    ]


@app.get("/events", response_class=HTMLResponse)
def events_page(request: Request, session: SessionDep):
    context = {
        "events": recent_notifications(session, 100),
        "report": crawl_module.latest_run(session),
    }
    return templates.TemplateResponse(request, "events.html", context)


@app.post("/categories")
def create_category(session: SessionDep, name: Annotated[str, Form(min_length=1)]):
    name = name.strip()
    exists = session.scalar(select(Category).where(Category.name == name))
    if name and not exists:
        session.add(Category(name=name))
        session.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/categories/{category_id}/rename")
def rename_category(
    session: SessionDep, category_id: int, name: Annotated[str, Form(max_length=100)] = ""
):
    """Новое название категории. Пустое или занятое другой категорией — без изменений."""
    category = session.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    name = name.strip()
    taken = session.scalar(
        select(Category).where(Category.name == name, Category.id != category_id)
    )
    if name and not taken:
        category.name = name
        session.commit()
    return RedirectResponse(f"/#category-{category_id}", status_code=303)


@app.post("/items/{item_id}/rename")
def rename_item(session: SessionDep, item_id: int, name: Annotated[str, Form(max_length=200)] = ""):
    """Новое название товара; пустое — без изменений."""
    item = get_item(session, item_id)
    if name.strip():
        item.name = name.strip()
        session.commit()
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items")
def create_item(
    session: SessionDep,
    name: Annotated[str, Form(min_length=1)],
    category_id: Annotated[int, Form()],
):
    session.add(Item(name=name.strip(), category_id=category_id))
    session.commit()
    return RedirectResponse("/", status_code=303)


def format_rub(kopecks: int | None) -> str:
    """1299000 → «12 990 ₽» (неразрывные пробелы, копейки — только если есть)."""
    if kopecks is None:
        return "—"
    rub, kop = divmod(kopecks, 100)
    text = f"{rub:,}".replace(",", " ")
    return f"{text},{kop:02d} ₽" if kop else f"{text} ₽"


templates.env.filters["rub"] = format_rub


def format_local(moment: datetime | None) -> str:
    """Время из БД (UTC) → местное время из настроек, «30.11 13:46»."""
    if moment is None:
        return "—"
    if moment.tzinfo is None:  # SQLite не хранит часовой пояс: в БД всегда UTC
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(ZoneInfo(get_settings().timezone)).strftime("%d.%m %H:%M")


templates.env.filters["local"] = format_local


def format_local_time(moment: datetime | None) -> str:
    """Только время, «14:00» — для строки состояния."""
    return format_local(moment)[-5:] if moment else "—"


templates.env.filters["local_time"] = format_local_time


def icon(name: str, cls: str = "") -> Markup:
    """Иконка Lucide из спрайта /static/icons.svg."""
    return Markup(
        f'<svg class="icon {escape(cls)}" aria-hidden="true">'
        f'<use href="/static/icons.svg#{escape(name)}"></use></svg>'
    )


def delta_percent(price: int | None, baseline: int | None) -> float | None:
    """Изменение цены от базовой в процентах: −3.3 — подешевело."""
    if not price or not baseline:
        return None
    return (price - baseline) / baseline * 100


def format_delta(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.1f}%".replace(".", ",").replace("-", "−")


def day_change(item: Item) -> float | None:
    """Изменение цены к вчерашней (или к предыдущему значению) в процентах, как в сводке."""
    best = best_price(item)
    previous = previous_price(item, utcnow())
    if best is None or previous is None:
        return None
    return delta_percent(best.price, previous[0])


def trend(value: float | None) -> Markup:
    """Бейдж динамики цены: ↘ 2,6% зелёный (подешевело), ↗ 2,6% красный (подорожало)."""
    if value is None:
        return Markup('<span class="faint">—</span>')
    if round(value, 1) == 0:
        return Markup('<span class="badge">0%</span>')
    down = value < 0
    text = f"{abs(value):.1f}%".replace(".", ",")
    return Markup(
        f'<span class="badge {"ok" if down else "err"}" '
        f'title="{"подешевело" if down else "подорожало"}">'
        f"{icon('trending-down' if down else 'trending-up')}{text}</span>"
    )


templates.env.filters["delta"] = format_delta
templates.env.globals.update(
    icon=icon,
    delta_percent=delta_percent,
    day_change=day_change,
    trend=trend,
    previous_price=lambda item: previous_price(item, utcnow()),
)
templates.env.globals["next_runs"] = lambda: (scheduler.next_crawl(), scheduler.next_digest())


def format_percent(hundredths: int) -> str:
    """750 → «7,5», 1000 → «10» (порог хранится в сотых долях процента)."""
    return f"{hundredths / 100:g}".replace(".", ",")


templates.env.filters["percent"] = format_percent
templates.env.filters["thousands"] = lambda n: f"{n:,}".replace(",", " ")
templates.env.globals.update(
    all_time_low=all_time_low,
    best_price=best_price,
    chart_data=lambda item: chart_data(item, get_settings().timezone),
    latest_point=latest_point,
    manual_point_today=manual_point_today,
    last_known_point=last_known_point,
    threshold_price=threshold_price,
)

AVAILABILITY_LABELS = {
    Availability.IN_STOCK: "в наличии",
    Availability.OUT_OF_STOCK: "нет в наличии",
    Availability.PREORDER: "под заказ",
    Availability.UNKNOWN: "наличие неизвестно",
}
templates.env.globals["availability_labels"] = AVAILABILITY_LABELS
templates.env.globals["app_version"] = __version__
templates.env.globals["crawl_running"] = is_crawl_running
# Крутится только кнопка, запустившая обход; остальные просто неактивны
templates.env.globals["crawl_spins"] = lambda key: (
    is_crawl_running() and crawl_module.progress.key == key
)
templates.env.globals["auth_warning"] = auth.misconfigured
templates.env.globals["login_required"] = auth.login_required


def get_item(session: Session, item_id: int) -> Item:
    item = session.get(Item, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Товар не найден")
    return item


def render_item(
    request: Request,
    item: Item,
    error: str | None = None,
    url: str = "",
    settings_error: str | None = None,
    offer_llm: bool = False,
    manual_error: tuple[int, str] | None = None,
    image_error: str | None = None,
    offer_manual: bool = False,
):
    """Страница товара; при ошибке — с её текстом (и введённой ссылкой для источника)."""
    context = {"item": item, "error": error, "url": url, "settings_error": settings_error}
    context["manual_error"] = manual_error
    context["image_error"] = image_error
    context["offer_manual"] = offer_manual
    return templates.TemplateResponse(
        request,
        "item.html",
        context | {"offer_llm": offer_llm},
        status_code=400 if error or settings_error or manual_error else 200,
    )


@app.get("/items/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, session: SessionDep, item_id: int):
    return render_item(request, get_item(session, item_id))


def save_image(session: Session, item: Item, data: bytes) -> None:
    if item.image is None:
        item.image = ItemImage(data=data)
    else:
        item.image.data = data
        item.image.updated_at = utcnow()
    session.commit()


@app.get("/items/{item_id}/image")
def item_image(request: Request, session: SessionDep, item_id: int):
    """Картинка товара. Адрес в шаблонах с ?v=<время>, поэтому кэшируется надолго."""
    image = session.get(ItemImage, item_id)
    if image is None:
        raise HTTPException(status_code=404, detail="Картинки нет")
    etag = f'"{int(image.updated_at.timestamp())}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(image.data, media_type=image.content_type, headers=headers)


@app.post("/items/{item_id}/image", response_class=HTMLResponse)
async def upload_image(request: Request, session: SessionDep, item_id: int, file: UploadFile):
    """Картинка с компьютера или телефона: уменьшается до WebP 512 px."""
    item = get_item(session, item_id)
    try:
        data = images.to_webp(await file.read(images.MAX_UPLOAD + 1))
    except images.ImageError as e:
        return render_item(request, item, image_error=str(e))
    save_image(session, item, data)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/image/fetch", response_class=HTMLResponse)
def fetch_image(request: Request, session: SessionDep, item_id: int):
    """Картинка со страницы магазина: сначала источники без ошибок."""
    item = get_item(session, item_id)
    sources = sorted(item.sources, key=lambda s: (not s.enabled, bool(s.last_error), s.id))
    try:
        data = images.image_from_shop([s.url for s in sources])
    except images.ImageError as e:
        return render_item(request, item, image_error=f"не удалось взять из магазина: {e}")
    save_image(session, item, data)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/image/delete")
def delete_image(session: SessionDep, item_id: int):
    item = get_item(session, item_id)
    item.image = None
    session.commit()
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/delete")
def delete_item(session: SessionDep, item_id: int):
    session.delete(get_item(session, item_id))  # источники и цены удалятся каскадом
    session.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/items/{item_id}/sources", response_class=HTMLResponse)
def add_source(
    request: Request,
    session: SessionDep,
    item_id: int,
    url: Annotated[str, Form(min_length=1)],
    use_llm: Annotated[bool, Form()] = False,
    manual: Annotated[bool, Form()] = False,
    reason: Annotated[str, Form(max_length=300)] = "",
):
    """Пробное сканирование: источник сохраняется, только если цена нашлась.

    Парсер не нашёл цену на открывшейся странице → предлагаем Claude (use_llm=true):
    такой источник и дальше проверяется через Claude.
    Проверка не прошла (капча, блокировка) → можно добавить без проверки (manual=true):
    источник сохраняется с ошибкой, цену вводят вручную; обход продолжает пробовать.
    """
    item = get_item(session, item_id)
    url = clean_url(url)
    if urlparse(url).scheme not in ("http", "https"):
        return render_item(request, item, "ссылка должна начинаться с http:// или https://", url)
    if session.scalar(select(Source).where(Source.url == url)):
        return render_item(request, item, "эта ссылка уже добавлена", url)

    if manual:
        source = Source(
            item=item,
            url=url,
            domain=domain_of(url),
            fail_streak=1,
            last_error=reason.strip() or "добавлена без проверки",
        )
        session.add(source)
        session.commit()
        # сразу открыть окно ручного ввода цены для нового источника
        return RedirectResponse(f"/items/{item_id}?enter={source.id}#source-{source.id}", 303)

    if use_llm:
        extractor = Extractor(session)
        result = check_source(
            url, llm=extractor if extractor.available else None, method=SourceMethod.LLM
        )
        session.commit()  # вызов Claude учитывается в лимите, даже неудачный
    else:
        result = check_source(url)
    if not result.ok:
        offer = result.llm_could_help and Extractor(session).available
        return render_item(request, item, result.error, url, offer_llm=offer, offer_manual=True)

    price = result.price
    source = Source(
        item=item,
        url=url,
        domain=domain_of(url),
        method=result.method,
        last_success_at=utcnow(),
    )
    session.add(
        PricePoint(
            source=source,
            regular_price=price.regular_price,
            sale_price=price.sale_price,
            effective_price=price.effective_price,
            availability=price.availability,
            method=result.method,
        )
    )
    if item.baseline_price is None:
        item.baseline_price = price.effective_price  # от неё считается порог в %
    session.commit()
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/sources/{source_id}/delete")
def delete_source(session: SessionDep, source_id: int):
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Источник не найден")
    item_id = source.item_id
    session.delete(source)
    session.commit()
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/sources/{source_id}/manual", response_class=HTMLResponse)
def save_manual_price(
    request: Request, session: SessionDep, source_id: int, price: Annotated[str, Form()] = ""
):
    """Цена, введённая вручную для источника с ошибкой обхода. Одна на день: повтор заменяет."""
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Источник не найден")
    amount = parse_price(price)
    if not amount:
        return render_item(
            request, source.item, manual_error=(source.id, "укажите цену, например 25 990")
        )
    today = manual_point_today(source)
    if today is not None:
        session.delete(today)
        session.flush()
        session.refresh(source)
    session.add(
        PricePoint(
            source=source,
            checked_at=utcnow(),
            regular_price=amount,
            effective_price=amount,
            availability=Availability.IN_STOCK,
            method=SourceMethod.MANUAL,
        )
    )
    session.commit()
    return RedirectResponse(f"/items/{source.item_id}#source-{source.id}", status_code=303)


@app.post("/sources/{source_id}/manual/delete")
def delete_manual_price(session: SessionDep, source_id: int):
    """Убрать цену, введённую вручную сегодня (например, по ошибке)."""
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Источник не найден")
    today = manual_point_today(source)
    if today is not None:
        session.delete(today)
        session.commit()
    return RedirectResponse(f"/items/{source.item_id}#source-{source.id}", status_code=303)


def parse_threshold(kind: str, value: str) -> tuple[ThresholdType | None, int | None, str | None]:
    """Форма порога → (тип, значение, ошибка). Пустой тип или значение — порога нет."""
    if not kind or not value.strip():
        return None, None, None
    if kind == ThresholdType.RUB:
        amount = parse_price(value)
        if not amount:
            return None, None, "порог в рублях: укажите цену, например 25 000"
        return ThresholdType.RUB, amount, None
    try:
        percent = float(value.replace(",", ".").replace("%", "").strip())
    except ValueError:
        percent = 0
    if not 0 < percent < 100:
        return None, None, "порог в процентах: число от 0 до 100, например 7,5"
    return ThresholdType.PERCENT, round(percent * 100), None


@app.post("/items/{item_id}/settings", response_class=HTMLResponse)
def update_item_settings(
    request: Request,
    session: SessionDep,
    item_id: int,
    threshold_type: Annotated[str, Form()] = "",
    threshold_value: Annotated[str, Form()] = "",
    in_digest: Annotated[bool | None, Form()] = None,  # нет поля — отслеживание не меняется
):
    item = get_item(session, item_id)
    kind, value, error = parse_threshold(threshold_type, threshold_value)
    if error:
        return render_item(request, item, settings_error=error)
    item.threshold_type, item.threshold_value = kind, value
    best = best_price(item)
    if kind == ThresholdType.PERCENT and best:
        # Порог в % считается от цены на момент сохранения (хранится в baseline_price)
        item.baseline_price = best.price
    if in_digest is not None:
        item.in_digest = in_digest
    session.commit()
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/track")
def track_item(session: SessionDep, item_id: int, on: Annotated[bool, Form()] = False):
    """«Отслеживать цену» / «Выключить»: уведомления о товаре в Telegram."""
    item = get_item(session, item_id)
    item.in_digest = on
    session.commit()
    return RedirectResponse(f"/items/{item_id}#notify", status_code=303)


def get_app_settings(session: Session) -> AppSettings:
    """Единственная строка настроек; создаётся со значениями по умолчанию при первом обращении."""
    settings = session.get(AppSettings, 1)
    if settings is None:
        settings = AppSettings(id=1)
        session.add(settings)
        session.commit()
    return settings


_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def parse_times(text: str) -> list[str] | None:
    """«8:00, 14:00,20:00» → ['08:00', '14:00', '20:00']; None, если формат неверный."""
    times = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if len(part) == 4 and part[1] == ":":
            part = "0" + part
        if not _TIME.match(part):
            return None
        times.append(part)
    return sorted(set(times)) or None


def render_settings(
    request: Request,
    settings: AppSettings,
    error: str | None = None,
    saved: bool = False,
    import_error: str | None = None,
    import_report=None,
    telegram_result: str | None = None,
    backup_result: str | None = None,
):
    context = {"s": settings, "error": error, "saved": saved}
    context |= {"import_error": import_error, "import_report": import_report}
    context |= {"telegram_ok": telegram.is_configured(), "telegram_result": telegram_result}
    env = get_settings()
    context |= {
        "backup_result": backup_result,
        "backup_files": backup_files(),
        "backup_encrypted": bool(env.backup_age_recipient),
        "backup_git": bool(env.backup_git_remote),
        "git_remote": env.backup_git_remote,
        "git_status": backup_module.read_git_status(env) if env.backup_git_remote else None,
        "git_key": backup_module.key_fingerprint(env.backup_ssh_key),
    }
    session = Session.object_session(settings)  # та же сессия, что у запроса
    context |= {
        "llm_available": Extractor(session).available,
        "llm_calls_today": llm.calls_today(session),
        "llm_last_ok": llm.last_success(session),
        "llm_token": llm.token_expires(),
    }
    status = 400 if error or import_error else 200
    return templates.TemplateResponse(request, "settings.html", context, status_code=status)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, session: SessionDep, saved: bool = False):
    return render_settings(request, get_app_settings(session), saved=saved)


@app.post("/settings", response_class=HTMLResponse)
def save_settings(
    request: Request,
    session: SessionDep,
    crawl_times: Annotated[str, Form()],
    digest_times: Annotated[str, Form()],
    quiet_start: Annotated[str, Form()],
    quiet_end: Annotated[str, Form()],
    llm_daily_limit: Annotated[int | None, Form(ge=0, le=1000)] = None,  # панель Claude
    digest_only_changes: Annotated[bool, Form()] = False,
    heartbeat: Annotated[bool, Form()] = False,
):
    settings = get_app_settings(session)
    crawl, digest = parse_times(crawl_times), parse_times(digest_times)
    quiet = parse_times(quiet_start), parse_times(quiet_end)
    error = None
    if crawl is None:
        error = "время обходов: формат ЧЧ:ММ через запятую, например 08:00, 14:00, 20:00"
    elif digest is None:
        error = "время сводки: формат ЧЧ:ММ через запятую, например 20:30"
    elif None in quiet or len(quiet[0]) != 1 or len(quiet[1]) != 1:
        error = "тихие часы: одно время начала и одно время конца, например 23:00 и 08:00"
    if error:
        session.rollback()
        return render_settings(request, settings, error)
    settings.crawl_times = ", ".join(crawl)
    settings.digest_times = ", ".join(digest)
    settings.quiet_start, settings.quiet_end = quiet[0][0], quiet[1][0]
    if llm_daily_limit is not None:
        settings.llm_daily_limit = llm_daily_limit
    settings.digest_only_changes = digest_only_changes
    settings.heartbeat = heartbeat
    session.commit()
    scheduler.set_times(crawl, digest)  # новое расписание действует сразу, без перезапуска
    return RedirectResponse("/settings?saved=true", status_code=303)


@app.post("/settings/llm")
def save_llm_settings(session: SessionDep, llm_daily_limit: Annotated[int, Form(ge=0, le=1000)]):
    get_app_settings(session).llm_daily_limit = llm_daily_limit
    session.commit()
    return RedirectResponse("/settings?saved=true#claude", status_code=303)


def run_crawl_in_background(
    item_ids: set[int] | None = None, scope: str = "все товары", key: str = "all"
) -> None:
    with SessionLocal() as session:
        notify_service.crawl_and_notify(session, item_ids, scope, key)


@app.post("/crawl")
def crawl_now(background: BackgroundTasks):
    """Запустить обход сейчас. Работает в фоне: страница не ждёт ~1 минуту."""
    if not is_crawl_running():
        background.add_task(run_crawl_in_background)
    return RedirectResponse("/?crawl=started", status_code=303)


@app.post("/categories/{category_id}/crawl")
def crawl_category(session: SessionDep, background: BackgroundTasks, category_id: int):
    """Обновить цены только товаров категории."""
    category = session.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    if not is_crawl_running():
        ids = {i.id for i in category.items if not i.archived}
        scope = f"категории «{category.name}»"
        background.add_task(run_crawl_in_background, ids, scope, f"category:{category_id}")
    return RedirectResponse(f"/?crawl=started#category-{category_id}", status_code=303)


@app.post("/items/{item_id}/crawl")
def crawl_item(session: SessionDep, background: BackgroundTasks, item_id: int):
    """Обновить цены одного товара — например, проверить проблемный источник."""
    item = get_item(session, item_id)
    if not is_crawl_running():
        scope = f"товара «{item.name}»"
        background.add_task(run_crawl_in_background, {item.id}, scope, f"item:{item.id}")
    return RedirectResponse(f"/items/{item_id}?crawl=started", status_code=303)


@app.get("/crawl/status")
def crawl_status():
    """Ход обхода для полосы прогресса (опрашивается страницей раз в секунду)."""
    p = crawl_module.progress
    return {
        "running": is_crawl_running(),
        "done": p.done,
        "total": p.total,
        "scope": p.scope,
        "key": p.key,
        "retrying": p.retrying,
        "failed": p.failed,  # источников с ошибкой в последнем обходе (после повторов)
        # Сколько секунд назад закончился последний обход: страница после нажатия кнопки
        # может не застать короткий обход (один товар) и по этому полю понимает, что он прошёл
        "finished_ago": None if p.finished_at is None else time.monotonic() - p.finished_at,
    }


@app.get("/export.toml")
def export_toml(session: SessionDep):
    """Скачать список товаров, порогов и ссылок одним файлом."""
    filename = f"price-tracker-{utcnow():%Y-%m-%d}.toml"
    return Response(
        export_items(session),
        media_type="application/toml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/import", response_class=HTMLResponse)
async def import_toml(request: Request, session: SessionDep, file: UploadFile):
    settings = get_app_settings(session)
    raw = await file.read()
    try:
        report = import_items(session, raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        session.rollback()  # ошибка посреди файла — не оставляем половину изменений
        message = "файл не в UTF-8" if isinstance(e, UnicodeDecodeError) else str(e)
        return render_settings(request, settings, import_error=message)
    return render_settings(request, settings, import_report=report)


@app.post("/categories/{category_id}/delete")
def delete_category(session: SessionDep, category_id: int):
    """Удалить можно только пустую категорию: товары сначала удаляются или переносятся."""
    category = session.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    if category.items:
        raise HTTPException(status_code=400, detail="В категории есть товары")
    session.delete(category)
    session.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/settings/telegram-test", response_class=HTMLResponse)
def telegram_test(request: Request, session: SessionDep):
    settings = get_app_settings(session)
    try:
        telegram.send_message("✅ Проверка связи: трекер цен может писать в этот чат.")
    except telegram.TelegramError as e:
        return render_settings(request, settings, telegram_result=f"⚠️ {e}")
    return render_settings(
        request, settings, telegram_result="Сообщение отправлено — проверьте чат."
    )


@app.post("/settings/digest-now", response_class=HTMLResponse)
def digest_now(request: Request, session: SessionDep):
    settings = get_app_settings(session)
    if not telegram.is_configured():
        return render_settings(request, settings, telegram_result="⚠️ Telegram не настроен")
    if not notify_service.send_digest(session):
        result = "Сводка пустая: изменений нет и ежедневное сообщение выключено."
    else:
        result = "Сводка поставлена в очередь и отправлена — проверьте чат."
    return render_settings(request, settings, telegram_result=result)


def safe_next(target: str) -> str:
    """Куда вернуться после входа: только свои страницы (не //evil.com и не https://...)."""
    return target if target.startswith("/") and not target.startswith("//") else "/"


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return templates.TemplateResponse(request, "login.html", {"next": safe_next(next)})


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    password: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
):
    ip = auth.client_ip(request)
    context = {"next": safe_next(next)}
    if auth.too_many_failures(ip):
        context["error"] = "Слишком много неудачных попыток. Подождите 15 минут."
        return templates.TemplateResponse(request, "login.html", context, status_code=429)
    if not auth.check_password(password):
        auth.record_failure(ip)
        context["error"] = "Неверный пароль."
        return templates.TemplateResponse(request, "login.html", context, status_code=401)
    auth.reset_failures(ip)
    request.session.clear()  # новая сессия после входа
    request.session["user"] = "owner"
    return RedirectResponse(safe_next(next), status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.post("/settings/backup-now", response_class=HTMLResponse)
def backup_now(request: Request, session: SessionDep):
    settings = get_app_settings(session)
    try:
        path = run_backup()
    except BackupError as e:
        return render_settings(request, settings, backup_result=f"⚠️ {e}")
    return render_settings(request, settings, backup_result=f"Копия сделана: {path.name}")


def backup_files() -> list[tuple[str, int, datetime]]:
    """Последние копии для страницы настроек: имя, размер в КБ, время."""
    folder = get_settings().backup_dir
    if not folder.exists():
        return []
    files = sorted(
        (p for p in folder.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True
    )
    return [
        (p.name, max(1, p.stat().st_size // 1024), datetime.fromtimestamp(p.stat().st_mtime, UTC))
        for p in files[:60]
    ]
