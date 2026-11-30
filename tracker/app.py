from collections.abc import Iterator
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tracker import __version__
from tracker.check import check_source
from tracker.db import SessionLocal
from tracker.models import Availability, Category, Item, PricePoint, Source, utcnow

BASE_DIR = Path(__file__).parent
app = FastAPI(title="Price tracker")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, session: SessionDep):
    categories = session.scalars(
        select(Category)
        .options(selectinload(Category.items).selectinload(Item.sources))
        .order_by(Category.name)
    ).all()
    return templates.TemplateResponse(request, "index.html", {"categories": categories})


@app.post("/categories")
def create_category(session: SessionDep, name: Annotated[str, Form(min_length=1)]):
    name = name.strip()
    exists = session.scalar(select(Category).where(Category.name == name))
    if name and not exists:
        session.add(Category(name=name))
        session.commit()
    return RedirectResponse("/", status_code=303)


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

AVAILABILITY_LABELS = {
    Availability.IN_STOCK: "в наличии",
    Availability.OUT_OF_STOCK: "нет в наличии",
    Availability.PREORDER: "предзаказ",
    Availability.UNKNOWN: "наличие неизвестно",
}
templates.env.globals["availability_labels"] = AVAILABILITY_LABELS


def get_item(session: Session, item_id: int) -> Item:
    item = session.get(Item, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Товар не найден")
    return item


def render_item(request: Request, item: Item, error: str | None = None, url: str = ""):
    """Страница товара; при ошибке добавления источника — с текстом ошибки и введённой ссылкой."""
    return templates.TemplateResponse(
        request,
        "item.html",
        {"item": item, "error": error, "url": url},
        status_code=400 if error else 200,
    )


@app.get("/items/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, session: SessionDep, item_id: int):
    return render_item(request, get_item(session, item_id))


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
):
    """Пробное сканирование: источник сохраняется, только если цена нашлась."""
    item = get_item(session, item_id)
    url = url.strip()
    if urlparse(url).scheme not in ("http", "https"):
        return render_item(request, item, "ссылка должна начинаться с http:// или https://", url)
    if session.scalar(select(Source).where(Source.url == url)):
        return render_item(request, item, "эта ссылка уже добавлена", url)

    result = check_source(url)
    if not result.ok:
        return render_item(request, item, result.error, url)

    price = result.price
    source = Source(
        item=item,
        url=url,
        domain=urlparse(url).netloc.removeprefix("www."),
        last_success_at=utcnow(),
    )
    session.add(
        PricePoint(
            source=source,
            regular_price=price.regular_price,
            sale_price=price.sale_price,
            effective_price=price.effective_price,
            availability=price.availability,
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
