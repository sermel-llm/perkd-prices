import io

import pytest
import respx
from PIL import Image

from tracker.images import (
    MAX_UPLOAD,
    ImageError,
    find_image_url,
    image_from_shop,
    to_webp,
)


def png(width=1600, height=900) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 40, 40)).save(out, "PNG")
    return out.getvalue()


def test_to_webp_shrinks_to_512():
    data = to_webp(png())
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "WEBP"
        assert img.size == (512, 288)


def test_small_image_not_enlarged():
    with Image.open(io.BytesIO(to_webp(png(100, 80)))) as img:
        assert img.size == (100, 80)


def test_not_an_image():
    with pytest.raises(ImageError, match="не картинка"):
        to_webp(b"<html>not an image</html>")


def test_too_big():
    with pytest.raises(ImageError, match="5 МБ"):
        to_webp(b"0" * (MAX_UPLOAD + 1))


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<meta property="og:image" content="/i/1.jpg">', "https://shop.ru/i/1.jpg"),
        (
            '<script type="application/ld+json">'
            '{"@type": "Product", "image": ["//cdn.ru/2.png"]}</script>',
            "https://cdn.ru/2.png",
        ),
        ('<img itemprop="image" src="3.webp">', "https://shop.ru/p/3.webp"),
        ("<p>нет картинки</p>", None),
    ],
)
def test_find_image_url(html, expected):
    assert find_image_url("https://shop.ru/p/1", html) == expected


@respx.mock
def test_image_from_shop_skips_pages_without_image():
    respx.get("https://a.ru/p").respond(200, text="<p>пусто</p>")
    respx.get("https://b.ru/p").respond(200, text='<meta property="og:image" content="/x.png">')
    respx.get("https://b.ru/x.png").respond(200, content=png(300, 300))
    data = image_from_shop(["https://a.ru/p", "https://b.ru/p"])
    with Image.open(io.BytesIO(data)) as img:
        assert img.size == (300, 300)


@respx.mock
def test_image_from_shop_reports_last_reason():
    respx.get("https://a.ru/p").respond(200, text='<meta property="og:image" content="/x.png">')
    respx.get("https://a.ru/x.png").respond(404)
    with pytest.raises(ImageError, match="HTTP 404"):
        image_from_shop(["https://a.ru/p"])
