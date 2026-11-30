from tracker.urls import clean_url, domain_of


def test_clean_url_strips_tracking():
    url = (
        "https://www.dns-shop.ru/product/4abd/pamat/?utm_medium=organic&utm_source=google"
        "&utm_referrer=https%3A%2F%2Fwww.google.com%2F"
    )
    assert clean_url(url) == "https://www.dns-shop.ru/product/4abd/pamat/"


def test_clean_url_keeps_meaningful_params_and_drops_fragment():
    assert clean_url(" https://a.ru/p?id=5&yclid=1#reviews ") == "https://a.ru/p?id=5"


def test_domain_of():
    assert domain_of("https://WWW.Regard.ru/product/1") == "regard.ru"
