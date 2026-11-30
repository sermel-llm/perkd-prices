from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tracker import __version__
from tracker.db import SessionLocal
from tracker.models import Category, Item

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
