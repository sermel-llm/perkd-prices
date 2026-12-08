"""Картинки товаров: загрузка файлом или со страницы магазина, приведение к WebP."""

import io
import json
from urllib.parse import urljoin

import httpx
from PIL import Image, UnidentifiedImageError
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from tracker.fetch import HEADERS, FetchError, fetch
from tracker.parsers import fetch_url, site_image

MAX_UPLOAD = 5 * 1024 * 1024  # 5 МБ: больше — не картинка товара, а фото с камеры
MAX_SIDE = 512  # px по большей стороне: хватает и для миниатюры, и для увеличения
# Защита от «картинки-бомбы»: огромное полотно в маленьком файле
Image.MAX_IMAGE_PIXELS = 40_000_000


class ImageError(Exception):
    """Картинку не удалось получить или разобрать. Текст показываем пользователю."""


def to_webp(data: bytes) -> bytes:
    """Любая картинка (JPEG, PNG, WebP, GIF…) → WebP не больше 512 px по большей стороне."""
    if len(data) > MAX_UPLOAD:
        raise ImageError("файл больше 5 МБ")
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            # Прозрачность сохраняем (WebP её умеет), палитру и CMYK приводим к RGB(A)
            mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
            out = io.BytesIO()
            img.convert(mode).save(out, "WEBP", quality=82, method=6)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise ImageError("это не картинка или формат не поддерживается") from e
    return out.getvalue()


def _jsonld_image(tree: HTMLParser) -> str | None:
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text())
        except ValueError:
            continue
        for entry in data if isinstance(data, list) else [data, *data.get("@graph", [])]:
            if not isinstance(entry, dict) or "Product" not in str(entry.get("@type")):
                continue
            image = entry.get("image")
            if isinstance(image, list):
                image = image[0] if image else None
            if isinstance(image, dict):
                image = image.get("url") or image.get("contentUrl")
            if isinstance(image, str) and image:
                return image
    return None


def find_image_url(page_url: str, html: str) -> str | None:
    """Адрес картинки товара на странице: og:image → JSON-LD Product → itemprop=image."""
    tree = HTMLParser(html)
    candidates = []
    for selector in ('meta[property="og:image"]', 'meta[name="og:image"]'):
        if node := tree.css_first(selector):
            candidates.append(node.attributes.get("content"))
    candidates.append(_jsonld_image(tree))
    if node := tree.css_first('[itemprop="image"]'):
        candidates.append(node.attributes.get("content") or node.attributes.get("src"))
    for url in candidates:
        if url and url.strip():
            return urljoin(page_url, url.strip())
    return None


def download(url: str, client: httpx.Client | None = None) -> bytes:
    """Скачать картинку, не больше 5 МБ (читаем потоком и обрываем при превышении)."""
    own = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
    try:
        with client.stream("GET", url) as response:
            if response.status_code >= 400:
                raise ImageError(f"картинка недоступна: HTTP {response.status_code}")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise ImageError("картинка больше 5 МБ")
                chunks.append(chunk)
    except httpx.HTTPError as e:
        raise ImageError(f"картинка недоступна: {type(e).__name__}") from e
    finally:
        if own:
            client.close()
    return b"".join(chunks)


def image_from_shop(urls: list[str], client: httpx.Client | None = None) -> bytes:
    """Картинка со страниц источников по очереди: первая найденная и разобранная."""
    reasons = []
    for page_url in urls:
        try:
            html = fetch(fetch_url(page_url), client)
            image_url = site_image(page_url, html) or find_image_url(page_url, html)
            if image_url is None:
                reasons.append("на странице нет картинки товара")
                continue
            return to_webp(download(image_url, client))
        except (FetchError, ImageError) as e:
            reasons.append(str(e))
    raise ImageError(reasons[-1] if reasons else "у товара нет источников")
