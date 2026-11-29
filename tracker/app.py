"""Веб-приложение трекера цен."""

from fastapi import FastAPI

from tracker import __version__

app = FastAPI(title="Price Tracker", version=__version__)


@app.get("/health")
def health() -> dict[str, str]:
    """Проверка, что сервис жив: используется при выкладке и мониторинге."""
    return {"status": "ok", "version": __version__}
