from pathlib import Path

import respx

from tracker.check import check_source

KNS = "https://www.kns.ru/product/x/"
KNS_HTML = (Path(__file__).parent / "fixtures" / "kns_1.html").read_text(encoding="utf-8")


@respx.mock
def test_check_ok_uses_site_parser():
    respx.get(KNS).respond(200, text=KNS_HTML)
    result = check_source(KNS)
    assert result.ok
    assert result.price.sale_price == 3319800
    assert result.error is None


@respx.mock
def test_check_blocked():
    respx.get(KNS).respond(403)
    result = check_source(KNS)
    assert not result.ok
    assert "HTTP 403" in result.error


@respx.mock
def test_check_no_price():
    respx.get(KNS).respond(200, text="<html><body>Товар снят с продажи</body></html>")
    assert check_source(KNS).error == "цена не найдена на странице"
