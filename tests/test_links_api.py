import json
from datetime import UTC, datetime, timedelta

import pytest

from app import services
from app.shortcodes import ALPHABET


def test_create_link_generates_code(make_link):
    link = make_link(url="https://example.com/a?b=1", title="Docs")
    assert len(link["code"]) == 7
    assert set(link["code"]) <= set(ALPHABET)
    assert link["short_url"] == f"https://lp.test/{link['code']}"
    assert link["target_url"] == "https://example.com/a?b=1"
    assert link["title"] == "Docs"
    assert link["status"] == "active"
    assert link["click_count"] == 0
    assert link["qr_png_url"].endswith(f"/{link['code']}/qr.png")
    assert link["qr_svg_url"].endswith(f"/{link['code']}/qr.svg")


def test_code_length_setting(make_settings):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.security import create_api_key

    application = create_app(make_settings(code_length=10))
    with application.state.sessionmaker() as session:
        _, raw = create_api_key(session, "k")
    with TestClient(application) as client:
        response = client.post("/api/links", json={"url": "https://e.com"}, headers={"X-API-Key": raw})
    application.state.engine.dispose()
    assert len(response.json()["code"]) == 10


def test_custom_alias(make_link):
    assert make_link(alias="spring-sale")["code"] == "spring-sale"


def test_duplicate_alias_is_conflict_case_insensitive(client, auth, make_link):
    make_link(alias="promo")
    response = client.post("/api/links", json={"url": "https://e.com", "alias": "PROMO"}, headers=auth)
    assert response.status_code == 409
    assert "already taken" in response.json()["detail"]


@pytest.mark.parametrize("alias", ["ab", "-start", "has space", "x" * 33, "dash/board", "api", "Dashboard"])
def test_invalid_alias_rejected(client, auth, alias):
    response = client.post("/api/links", json={"url": "https://e.com", "alias": alias}, headers=auth)
    assert response.status_code == 422


@pytest.mark.parametrize("url", ["ftp://example.com/file", "javascript:alert(1)", "not a url", "example.com"])
def test_bad_urls_rejected(client, auth, url):
    assert client.post("/api/links", json={"url": url}, headers=auth).status_code == 422


def test_overlong_url_rejected(client, auth):
    url = "https://example.com/" + "a" * 2040  # under pydantic's cap, over our 2048 limit
    response = client.post("/api/links", json={"url": url}, headers=auth)
    assert response.status_code == 422
    assert "longer than" in response.json()["detail"]


def test_a_link_cannot_lead_back_to_this_server(client, auth, make_link):
    code = make_link()["code"]
    for url in (f"https://lp.test/{code}", "http://LP.test:80/", "https://user@lp.test/x"):
        assert client.post("/api/links", json={"url": url}, headers=auth).status_code == 422
        answer = client.patch(f"/api/links/{code}", json={"url": url}, headers=auth)
        assert "in circles" in answer.json()["detail"]
    for url in ("https://lp.test:3000/", "https://www.lp.test/", "https://lp.test.example.com/"):
        make_link(url=url)


def test_expiry_must_be_in_future(client, auth):
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    response = client.post("/api/links", json={"url": "https://e.com", "expires_at": past}, headers=auth)
    assert response.status_code == 422


def test_expiry_and_max_clicks_are_stored(make_link):
    future = datetime.now(UTC) + timedelta(days=2)
    link = make_link(expires_at=future.isoformat(), max_clicks=5)
    assert link["max_clicks"] == 5
    assert abs(datetime.fromisoformat(link["expires_at"]) - future) < timedelta(seconds=1)


def test_naive_expiry_is_treated_as_utc(make_link):
    future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None, microsecond=0)
    link = make_link(expires_at=future.isoformat())
    assert datetime.fromisoformat(link["expires_at"]) == future.replace(tzinfo=UTC)


def test_max_clicks_must_be_positive(client, auth):
    response = client.post("/api/links", json={"url": "https://e.com", "max_clicks": 0}, headers=auth)
    assert response.status_code == 422


@pytest.mark.parametrize(
    "field",
    [
        {"expires_at": "9999-12-31T23:59:59-14:00"},
        {"max_clicks": 2**31},
        {"max_clicks": 10**20},
        {"title": "a\0b"},
        {"title": "\ud800"},
        {"url": "https://example.com/\ud800"},
    ],
)
def test_what_no_database_can_hold_is_refused(client, auth, make_link, field):
    code = make_link()["code"]
    headers = auth | {"Content-Type": "application/json"}
    for method, path, body in (
        ("POST", "", {"url": "https://example.com"} | field),
        ("PATCH", f"/{code}", field),
    ):
        answer = client.request(method, f"/api/links{path}", content=json.dumps(body), headers=headers)
        assert answer.status_code == 422, answer.text
        assert answer.json()["detail"][0]["loc"] == ["body", *field]


@pytest.mark.parametrize("query", [f"offset={10**20}", "q=%00"])
def test_a_list_that_no_database_can_give_is_refused(client, auth, query):
    assert client.get(f"/api/links?{query}", headers=auth).status_code == 422


@pytest.mark.parametrize("code", ["%00abc", "%F0%9F%8E%84abc", "a" * 5000, "ab", "'--"])
def test_what_cannot_be_a_code_is_just_not_found(client, auth, code):
    for path in (f"/{code}", f"/{code}/qr.svg", f"/api/links/{code}"):
        assert client.get(path, headers=auth).status_code == 404


def test_get_link(client, auth, make_link):
    link = make_link()
    response = client.get(f"/api/links/{link['code']}", headers=auth)
    assert response.status_code == 200
    assert response.json() == link


def test_unknown_link_is_404(client, auth):
    assert client.get("/api/links/nope", headers=auth).status_code == 404


def test_links_are_private_to_their_key(client, other_auth, make_link):
    code = make_link()["code"]
    assert client.get(f"/api/links/{code}", headers=other_auth).status_code == 404
    assert client.delete(f"/api/links/{code}", headers=other_auth).status_code == 404
    assert client.get(f"/api/links/{code}/stats", headers=other_auth).status_code == 404
    assert client.get("/api/links", headers=other_auth).json()["total"] == 0


def test_list_paginates_newest_first(client, auth, make_link):
    codes = [make_link(alias=f"link-{i}")["code"] for i in range(5)]
    page = client.get("/api/links?limit=2&offset=0", headers=auth).json()
    assert page["total"] == 5
    assert page["limit"] == 2
    assert [item["code"] for item in page["items"]] == ["link-4", "link-3"]
    rest = client.get("/api/links?limit=10&offset=2", headers=auth).json()
    assert [item["code"] for item in rest["items"]] == list(reversed(codes[:3]))


def test_list_search(client, auth, make_link):
    make_link(alias="summer", url="https://shop.example.com/summer")
    make_link(alias="winter", title="Winter Catalogue")
    make_link(alias="other", url="https://elsewhere.org")

    def found(q):
        return {i["code"] for i in client.get(f"/api/links?q={q}", headers=auth).json()["items"]}

    assert found("shop.example") == {"summer"}
    assert found("catalogue") == {"winter"}
    assert found("WIN") == {"winter"}
    assert found("zzz") == set()


def test_search_takes_wildcards_and_accents_as_they_are(client, auth, make_link):
    for title in ("100% off", "1000 off", "Été"):
        make_link(title=title)
    for query, title in (("100%", "100% off"), ("Été", "Été")):
        found = client.get("/api/links", params={"q": query}, headers=auth).json()["items"]
        assert [link["title"] for link in found] == [title]


def test_list_validates_limits(client, auth):
    assert client.get("/api/links?limit=0", headers=auth).status_code == 422
    assert client.get("/api/links?limit=101", headers=auth).status_code == 422
    assert client.get("/api/links?offset=-1", headers=auth).status_code == 422


def test_update_link(client, auth, make_link):
    code = make_link(title="Old")["code"]
    future = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    response = client.patch(
        f"/api/links/{code}",
        json={"url": "https://new.example.com/", "title": "New", "expires_at": future, "max_clicks": 9},
        headers=auth,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["target_url"] == "https://new.example.com/"
    assert body["title"] == "New"
    assert body["max_clicks"] == 9
    assert body["expires_at"] is not None


def test_update_can_clear_optional_fields(client, auth, make_link):
    future = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    code = make_link(title="T", expires_at=future, max_clicks=3)["code"]
    body = client.patch(
        f"/api/links/{code}", json={"title": None, "expires_at": None, "max_clicks": None}, headers=auth
    ).json()
    assert body["title"] is None
    assert body["expires_at"] is None
    assert body["max_clicks"] is None


def test_update_disable_and_enable(client, auth, make_link):
    code = make_link()["code"]
    assert client.patch(f"/api/links/{code}", json={"is_active": False}, headers=auth).json()["status"] == (
        "disabled"
    )
    assert client.patch(f"/api/links/{code}", json={"is_active": True}, headers=auth).json()["status"] == (
        "active"
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"url": None},
        {"is_active": None},
        {"url": "ftp://x.com"},
        {"url": "https://e.com/" + "a" * 2040},
        {"expires_at": "2000-01-01T00:00:00Z"},
        {"max_clicks": -1},
    ],
)
def test_update_rejects_bad_values(client, auth, make_link, payload):
    code = make_link()["code"]
    assert client.patch(f"/api/links/{code}", json=payload, headers=auth).status_code == 422


def test_delete_link_removes_it_and_its_clicks(client, auth, make_link, db):
    from sqlalchemy import func, select

    from app.models import Click

    code = make_link()["code"]
    client.get(f"/{code}", follow_redirects=False)
    assert db.scalar(select(func.count()).select_from(Click)) == 1
    assert client.delete(f"/api/links/{code}", headers=auth).status_code == 204
    assert client.get(f"/api/links/{code}", headers=auth).status_code == 404
    assert client.get(f"/{code}", follow_redirects=False).status_code == 404
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Click)) == 0


def test_code_collision_retries(monkeypatch, make_link):
    taken = make_link()["code"]
    codes = iter([taken, taken, "fresh12"])
    monkeypatch.setattr(services, "generate_code", lambda _length: next(codes))
    assert make_link()["code"] == "fresh12"


def test_code_space_exhausted(monkeypatch, client, auth, make_link):
    taken = make_link()["code"]
    monkeypatch.setattr(services, "generate_code", lambda _length: taken)
    response = client.post("/api/links", json={"url": "https://e.com"}, headers=auth)
    assert response.status_code == 503


def test_insert_race_is_retried(monkeypatch, make_link):
    """If another request grabs the code between our check and insert, we try a new code."""
    taken = make_link()["code"]
    codes = iter([taken, "fresh34"])
    monkeypatch.setattr(services, "generate_code", lambda _length: next(codes))
    monkeypatch.setattr(services, "_code_taken", lambda _db, _code: False)
    assert make_link()["code"] == "fresh34"


def test_alias_insert_race_is_conflict(monkeypatch, client, auth, make_link):
    make_link(alias="racy")
    monkeypatch.setattr(services, "_alias_taken", lambda _db, _alias: False)
    response = client.post("/api/links", json={"url": "https://e.com", "alias": "racy"}, headers=auth)
    assert response.status_code == 409
    assert "already taken" in response.json()["detail"]
