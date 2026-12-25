import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.models import Click, Link

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1"
WINDOWS_CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def test_redirect_records_click(client, auth, make_link):
    link = make_link(url="https://example.com/landing")
    response = client.get(
        f"/{link['code']}",
        headers={"referer": "https://www.google.com/search?q=x", "user-agent": IPHONE, "cf-ipcountry": "pk"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/landing"
    assert response.headers["cache-control"] == "no-store"
    detail = client.get(f"/api/links/{link['code']}", headers=auth).json()
    assert detail["click_count"] == 1
    stats = client.get(f"/api/links/{link['code']}/stats", headers=auth).json()
    assert stats["referrers"] == [{"name": "google.com", "clicks": 1}]
    assert stats["countries"] == [{"name": "PK", "clicks": 1}]
    assert stats["devices"] == [{"name": "mobile", "clicks": 1}]
    assert stats["browsers"] == [{"name": "Safari", "clicks": 1}]


def test_unknown_code_is_404_page(client):
    response = client.get("/does-not-exist", follow_redirects=False)
    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]
    assert "Link not found" in response.text


def test_an_alias_can_be_typed_in_capitals(client, make_link):
    make_link(alias="spring-sale", url="https://example.com/spring")
    make_link(alias="Winter", url="https://example.com/winter")
    for typed, target in (("Spring-Sale", "spring"), ("SPRING-SALE", "spring"), ("Winter", "winter")):
        answer = client.get(f"/{typed}", follow_redirects=False)
        assert answer.headers["location"] == f"https://example.com/{target}"
    assert client.get("/winter").status_code == 404


def test_disabled_link_is_410(client, auth, make_link):
    code = make_link()["code"]
    client.patch(f"/api/links/{code}", json={"is_active": False}, headers=auth)
    response = client.get(f"/{code}", follow_redirects=False)
    assert response.status_code == 410
    assert "Link unavailable" in response.text


def test_expired_link_is_410_and_not_counted(client, auth, make_link, db):
    code = make_link(expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat())["code"]
    db.execute(
        update(Link).where(Link.code == code).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    db.commit()
    assert client.get(f"/{code}", follow_redirects=False).status_code == 410
    body = client.get(f"/api/links/{code}", headers=auth).json()
    assert body["status"] == "expired"
    assert body["click_count"] == 0


def test_max_clicks_limit(client, auth, make_link):
    code = make_link(max_clicks=2)["code"]
    assert client.get(f"/{code}", follow_redirects=False).status_code == 302
    assert client.get(f"/{code}", follow_redirects=False).status_code == 302
    assert client.get(f"/{code}", follow_redirects=False).status_code == 410
    body = client.get(f"/api/links/{code}", headers=auth).json()
    assert body["status"] == "limit_reached"
    assert body["click_count"] == 2


WHATSAPP = "WhatsApp/2.24.20.89 A"


@pytest.mark.parametrize(
    "agent", [WHATSAPP, "facebookexternalhit/1.1", "Slackbot-LinkExpanding 1.0 (+https://x.co)"]
)
def test_a_preview_in_a_chat_is_not_a_click(client, auth, make_link, agent):
    code = make_link(url="https://example.com/landing")["code"]
    seen = client.get(f"/{code}", headers={"User-Agent": agent}, follow_redirects=False)
    assert (seen.status_code, seen.headers["location"]) == (302, "https://example.com/landing")
    stats = client.get(f"/api/links/{code}/stats", headers=auth).json()
    assert (stats["total_clicks"], stats["clicks_in_period"], stats["unique_visitors"]) == (0, 0, 0)


def test_a_preview_neither_uses_up_a_limited_link_nor_gives_it_away(client, make_link):
    code = make_link(url="https://example.com/secret", max_clicks=1)["code"]
    seen = client.get(f"/{code}", headers={"User-Agent": WHATSAPP}, follow_redirects=False)
    assert seen.status_code == 200
    assert "limited number of times" in seen.text
    assert "secret" not in seen.text + str(seen.headers)
    assert client.get(f"/{code}", follow_redirects=False).status_code == 302
    assert client.get(f"/{code}", follow_redirects=False).status_code == 410
    assert client.get(f"/{code}", headers={"User-Agent": WHATSAPP}).status_code == 410


def test_head_shows_where_a_link_goes_without_a_click(client, auth, make_link):
    code = make_link(url="https://example.com/landing")["code"]
    seen = client.head(f"/{code}", follow_redirects=False)
    assert (seen.status_code, seen.headers["location"]) == (302, "https://example.com/landing")
    limited = client.head(f"/{make_link(max_clicks=1)['code']}", follow_redirects=False)
    assert (limited.status_code, "location" in limited.headers, limited.text) == (200, False, "")
    assert client.head("/nothing-here").status_code == 404
    assert client.head("/health").status_code == 200
    assert client.get(f"/api/links/{code}", headers=auth).json()["click_count"] == 0


def test_a_click_limit_holds_when_everyone_clicks_at_once(client, auth, make_link):
    codes = [make_link(max_clicks=limit)["code"] for limit in (1, 3)]
    with ThreadPoolExecutor(8) as pool:
        for code, limit in zip(codes, (1, 3), strict=True):
            answers = list(
                pool.map(lambda _, c=code: client.get(f"/{c}", follow_redirects=False).status_code, range(24))
            )
            assert (answers.count(302), answers.count(410)) == (limit, 24 - limit)
            assert client.get(f"/api/links/{code}/stats", headers=auth).json()["clicks_in_period"] == limit


def test_stats_counts_unique_visitors_and_days(client, auth, make_link, db):
    link = make_link()
    code = link["code"]
    for ip in ["198.51.100.1", "198.51.100.1", "198.51.100.2"]:
        client.get(
            f"/{code}", headers={"x-forwarded-for": ip, "user-agent": WINDOWS_CHROME}, follow_redirects=False
        )
    # Move one click three days back so it lands on another day.
    first = db.query(Click).order_by(Click.id).first()
    first.created_at = datetime.now(UTC) - timedelta(days=3)
    db.commit()

    stats = client.get(f"/api/links/{code}/stats?days=7", headers=auth).json()
    assert stats["total_clicks"] == 3
    assert stats["clicks_in_period"] == 3
    assert stats["period_days"] == 7
    assert len(stats["days"]) == 7
    assert stats["days"][-1]["date"] == datetime.now(UTC).date().isoformat()
    by_day = {d["date"]: d["clicks"] for d in stats["days"]}
    assert by_day[(datetime.now(UTC) - timedelta(days=3)).date().isoformat()] == 1
    assert by_day[datetime.now(UTC).date().isoformat()] == 2
    assert stats["referrers"] == [{"name": "direct", "clicks": 3}]
    assert stats["countries"] == [{"name": "unknown", "clicks": 3}]
    assert stats["devices"] == [{"name": "desktop", "clicks": 3}]
    assert stats["browsers"] == [{"name": "Chrome", "clicks": 3}]
    assert stats["first_click"] < stats["last_click"]

    # Without trusted proxy headers every request comes from the test client IP.
    assert stats["unique_visitors"] == 1

    short = client.get(f"/api/links/{code}/stats?days=2", headers=auth).json()
    assert short["clicks_in_period"] == 2
    assert short["total_clicks"] == 3


def test_unique_visitors_with_trusted_proxy(make_settings):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.security import create_api_key

    application = create_app(make_settings(trust_proxy_headers=True, proxy_count=2))
    with application.state.sessionmaker() as session:
        _, raw = create_api_key(session, "k")
    auth = {"X-API-Key": raw}
    with TestClient(application) as client:
        code = client.post("/api/links", json={"url": "https://e.com"}, headers=auth).json()["code"]
        for ip in ["198.51.100.1", "198.51.100.1", "198.51.100.2"]:
            client.get(f"/{code}", headers={"x-forwarded-for": f"{ip}, 10.0.0.1"}, follow_redirects=False)
        client.get(f"/{code}", headers={"x-real-ip": "198.51.100.3"}, follow_redirects=False)
        stats = client.get(f"/api/links/{code}/stats", headers=auth).json()
    application.state.engine.dispose()
    assert stats["unique_visitors"] == 3


def test_stats_empty_link(client, auth, make_link):
    stats = client.get(f"/api/links/{make_link()['code']}/stats?days=1", headers=auth).json()
    assert stats["clicks_in_period"] == 0
    assert stats["unique_visitors"] == 0
    assert stats["first_click"] is None
    assert stats["days"][0]["clicks"] == 0
    assert stats["referrers"] == []


def test_stats_days_bounds(client, auth, make_link):
    code = make_link()["code"]
    assert client.get(f"/api/links/{code}/stats?days=0", headers=auth).status_code == 422
    assert client.get(f"/api/links/{code}/stats?days=366", headers=auth).status_code == 422


def test_top_lists_are_sorted_and_capped(client, auth, make_link):
    code = make_link()["code"]
    for i in range(12):
        for _ in range(i + 1):
            client.get(f"/{code}", headers={"referer": f"https://site{i}.example/"}, follow_redirects=False)
    stats = client.get(f"/api/links/{code}/stats", headers=auth).json()
    assert len(stats["referrers"]) == 10
    assert stats["referrers"][0] == {"name": "site11.example", "clicks": 12}
    counts = [r["clicks"] for r in stats["referrers"]]
    assert counts == sorted(counts, reverse=True)


def test_csv_export(client, auth, make_link):
    code = make_link()["code"]
    client.get(
        f"/{code}", headers={"referer": "https://news.example/", "user-agent": IPHONE}, follow_redirects=False
    )
    client.get(f"/{code}", follow_redirects=False)
    response = client.get(f"/api/links/{code}/clicks.csv", headers=auth)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert f'filename="{code}-clicks.csv"' in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["timestamp_utc", "referrer", "country", "device", "browser", "visitor"]
    assert len(rows) == 3
    assert rows[1][1] == "news.example"
    assert rows[1][3] == "mobile"
    assert len(rows[1][5]) == 12
    assert "testclient" not in response.text  # raw IPs never appear


def test_qr_png(client, make_link):
    code = make_link()["code"]
    response = client.get(f"/{code}/qr.png?scale=4")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")


def test_qr_svg(client, make_link):
    code = make_link()["code"]
    response = client.get(f"/{code}/qr.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.text.lstrip().startswith("<svg")


def test_qr_unknown_and_bad_scale(client, make_link):
    assert client.get("/missing/qr.png").status_code == 404
    assert client.get("/missing/qr.svg").status_code == 404
    code = make_link()["code"]
    assert client.get(f"/{code}/qr.png?scale=50").status_code == 422
