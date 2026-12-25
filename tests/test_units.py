from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi import Request

from app.analytics import (
    client_ip,
    country_from_headers,
    opens_by_itself,
    parse_user_agent,
    referrer_host,
    visitor_hash,
)
from app.ratelimit import SlidingWindowLimiter
from app.shortcodes import generate_code, validate_alias
from app.timeutil import as_utc

CUBOT_PHONE = (
    "Mozilla/5.0 (Linux; Android 9; CUBOT_X18_Plus) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
)


@pytest.mark.parametrize(
    ("referer", "expected"),
    [
        (None, None),
        ("", None),
        ("https://www.Google.com/search?q=1", "google.com"),
        ("http://news.ycombinator.com/item?id=1", "news.ycombinator.com"),
        ("android-app://com.slack/", "com.slack"),
        ("not a url", None),
        ("http://[::1", None),
        ("http://[2001:db8::1]:8000/", "2001:db8::1"),
        ("https://xn--bcher-kva.example/", "xn--bcher-kva.example"),
        ("http://=1+1/", None),
        ('http://@sum(a1:a9)"/', None),
        ("http://" + "a" * 300 + ".com/", None),
        ("http://a\0b/", None),
    ],
)
def test_referrer_host(referer, expected):
    assert referrer_host(referer) == expected


@pytest.mark.parametrize(
    ("ua", "device", "browser"),
    [
        (None, "other", "other"),
        ("curl/8.5.0", "bot", "bot"),
        ("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "bot", "bot"),
        ("Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36", "desktop", "Chrome"),
        (
            "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0",
            "desktop",
            "Edge",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 OPR/115.0",
            "desktop",
            "Opera",
        ),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "desktop", "Firefox"),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15",
            "desktop",
            "Safari",
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
            "mobile",
            "Safari",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
            "mobile",
            "Chrome",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "tablet",
            "Chrome",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 SamsungBrowser/25.0 Chrome/121.0 Mobile Safari/537.36",
            "mobile",
            "Samsung Internet",
        ),
        (
            "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
            "tablet",
            "Safari",
        ),
        ("SomethingOdd/1.0", "desktop", "other"),
        (CUBOT_PHONE, "mobile", "Chrome"),
    ],
)
def test_parse_user_agent(ua, device, browser):
    assert parse_user_agent(ua) == (device, browser)


@pytest.mark.parametrize(
    ("ua", "alone"),
    [
        (None, False),
        ("", False),
        (CUBOT_PHONE, False),
        ("curl/8.5.0", False),  # somebody typed that
        ("WhatsApp/2.24.20.89 A", True),
        ("Mozilla/5.0 (Macintosh) facebookexternalhit/1.1 Facebot Twitterbot/1.0", True),  # iMessage
        ("TelegramBot (like TwitterBot)", True),
        ("http.rb/5.1.1 (Mastodon/4.2.1; +https://mastodon.social/)", True),
        ("Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)", True),
    ],
)
def test_opens_by_itself(ua, alone):
    assert opens_by_itself(ua) is alone


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, None),
        ({"cf-ipcountry": "de"}, "DE"),
        ({"cf-ipcountry": "XX"}, None),
        ({"cf-ipcountry": "T1"}, None),
        ({"cf-ipcountry": "USA"}, None),
        ({"cloudfront-viewer-country": "FR"}, "FR"),
        ({"cf-ipcountry": "XX", "x-country-code": "JP"}, "JP"),
    ],
)
def test_country_from_headers(headers, expected):
    assert country_from_headers(headers) == expected


@pytest.mark.parametrize(
    ("proxies", "headers", "expected"),
    [
        (0, {"x-forwarded-for": "198.51.100.1", "x-real-ip": "198.51.100.1"}, "192.0.2.9"),
        (1, {}, "192.0.2.9"),
        (1, {"x-forwarded-for": "198.51.100.1"}, "198.51.100.1"),
        (1, {"x-forwarded-for": "1.1.1.1, 198.51.100.1"}, "198.51.100.1"),
        (2, {"x-forwarded-for": "1.1.1.1, 198.51.100.1, 10.0.0.1"}, "198.51.100.1"),
        (2, {"x-forwarded-for": "198.51.100.1"}, "192.0.2.9"),  # it didn't come through both
        (1, {"x-forwarded-for": "198.51.100.1:5123"}, "198.51.100.1"),
        (1, {"x-forwarded-for": "[2001:db8::1]:5123"}, "2001:db8::1"),
        (1, {"x-forwarded-for": "2001:DB8:0::1"}, "2001:db8::1"),
        (1, {"x-forwarded-for": "unknown"}, "192.0.2.9"),
        (1, {"x-real-ip": "198.51.100.7"}, "198.51.100.7"),
    ],
)
def test_client_ip(proxies, headers, expected):
    raw = [(name.encode(), value.encode()) for name, value in headers.items()]
    request = Request({"type": "http", "headers": raw, "client": ("192.0.2.9", 4000)})
    assert client_ip(request, proxies) == expected


def test_visitor_hash_is_salted_and_stable():
    assert visitor_hash("1.2.3.4", "a") == visitor_hash("1.2.3.4", "a")
    assert visitor_hash("1.2.3.4", "a") != visitor_hash("1.2.3.4", "b")
    assert "1.2.3.4" not in visitor_hash("1.2.3.4", "a")


def test_generate_code():
    codes = {generate_code(8) for _ in range(200)}
    assert len(codes) == 200
    assert all(len(c) == 8 for c in codes)
    assert not any(ch in "".join(codes) for ch in "0O1lI")


def test_validate_alias():
    assert validate_alias("my-link_2") == "my-link_2"
    with pytest.raises(ValueError, match="reserved"):
        validate_alias("health")
    with pytest.raises(ValueError, match="3-32"):
        validate_alias("a!")


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_sliding_window_limits_and_recovers():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(2, window_seconds=10, clock=clock)
    assert limiter.hit("a").remaining == 1
    assert limiter.hit("a").remaining == 0
    blocked = limiter.hit("a")
    assert not blocked.allowed
    assert blocked.reset_after == pytest.approx(10)
    assert limiter.hit("b").allowed  # separate bucket
    clock.now += 5
    assert not limiter.hit("a").allowed
    clock.now += 5.01
    assert limiter.hit("a").allowed


def test_sliding_window_prunes_idle_keys():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(5, window_seconds=1, clock=clock)
    for i in range(999):
        limiter.hit(f"k{i}")
    assert len(limiter) == 999
    clock.now += 2
    limiter.hit("fresh")  # 1000th call triggers a prune
    assert len(limiter) == 1


def test_as_utc():
    assert as_utc(None) is None
    naive = datetime(2026, 1, 1, 12, 0)
    assert as_utc(naive) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    plus5 = datetime(2026, 1, 1, 17, 0, tzinfo=timezone(timedelta(hours=5)))
    assert as_utc(plus5) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
