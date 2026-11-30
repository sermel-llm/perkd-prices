"""Скачивает стартовые страницы в tests/fixtures/ и показывает, что нашёл парсер.

Запуск: python scripts/save_fixtures.py
"""

import time
from pathlib import Path
from urllib.parse import urlparse

from tracker.fetch import FetchError, fetch
from tracker.parsers.generic import parse_generic

URLS = [
    "https://www.kns.ru/product/operativnaya-pamyat-crucial-crucial/",
    "https://www.kns.ru/product/ssd-disk-samsung-9100-pro-1tb-mz-vap1t0bw/",
    "https://www.nix.ru/autocatalog/memory_modules_Crucial/Crucial-CT16G56C46S5-DDR5-SODIMM-16Gb-PC5-44800-CL46-for-NoteBook_814467.html",
    "https://www.nix.ru/autocatalog/ssd_samsung/SSD-1-Tb-M2-2280-M-Samsung-9100-PRO-MZ-VAP1T0BW-RTL_891351.html",
    "https://www.oldi.ru/catalog/element/02125551/",
    "https://www.oldi.ru/catalog/element/02152967/",
    "https://www.regard.ru/product/681414/operativnaia-pamiat-16gb-ddr5-5600mhz-crucial-so-dimm-ct16g56c46s5",
    "https://www.regard.ru/product/737812/nakopitel-ssd-1tb-samsung-9100-pro-mz-vap1t0bw",
    "https://www.regard.ru/product/766721/operativnaia-pamiat-16gb-ddr5-5600mhz-crucial-so-dimm-ct16g56c46s5-oem",
    "https://www.xcom-shop.ru/crucial_ct16g56c46s5_1139098.html",
    "https://www.xcom-shop.ru/samsung_9100_pro_1199207.html",
]
OUT = Path("tests/fixtures")


def main():
    counters: dict[str, int] = {}
    for url in URLS:
        domain = urlparse(url).netloc.removeprefix("www.")
        counters[domain] = counters.get(domain, 0) + 1
        name = f"{domain.split('.')[0]}_{counters[domain]}.html"
        try:
            html = fetch(url)
        except FetchError as e:
            print(f"✗ {name:12} {e}")
            continue
        (OUT / name).write_text(html, encoding="utf-8")
        result = parse_generic(html)
        found = (
            f"{result.regular_price / 100:.0f} ₽, {result.availability}"
            if result
            else "цена не найдена"
        )
        print(f"✓ {name:12} {len(html) // 1024} КБ → {found}")
        time.sleep(2)  # вежливая пауза, чтобы не нагружать магазины


if __name__ == "__main__":
    main()
