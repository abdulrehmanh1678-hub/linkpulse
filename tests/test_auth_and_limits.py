from fastapi.testclient import TestClient

from app.main import create_app
from app.security import create_api_key, display_prefix, generate_api_key, hash_api_key


def test_missing_key_is_401(client):
    response = client.get("/api/links")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_wrong_key_is_401(client):
    assert client.get("/api/links", headers={"X-API-Key": "lp_wrong"}).status_code == 401


def test_bearer_token_works(client, api_key):
    response = client.get("/api/me", headers={"Authorization": f"Bearer {api_key}"})
    assert response.status_code == 200
    assert response.json()["name"] == "tests"
    assert response.json()["prefix"] == display_prefix(api_key)


def test_revoked_key_is_401(client, db, api_key, auth):
    from sqlalchemy import select

    from app.models import ApiKey

    row = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(api_key)))
    row.revoked = True
    db.commit()
    assert client.get("/api/me", headers=auth).status_code == 401


def test_raw_keys_are_not_stored(db, api_key):
    from sqlalchemy import select

    from app.models import ApiKey

    stored = db.scalars(select(ApiKey.key_hash)).all()
    assert api_key not in stored
    assert hash_api_key(api_key) in stored


def test_generated_keys_are_unique_and_prefixed():
    keys = {generate_api_key() for _ in range(50)}
    assert len(keys) == 50
    assert all(k.startswith("lp_") and len(k) > 40 for k in keys)


def _limited_app(make_settings, **limits):
    application = create_app(make_settings(**limits))
    with application.state.sessionmaker() as session:
        _, raw = create_api_key(session, "limited")
    return application, {"X-API-Key": raw}


def test_api_rate_limit(make_settings):
    application, auth = _limited_app(make_settings, rate_limit_api_per_minute=3)
    with TestClient(application) as client:
        first = client.get("/api/me", headers=auth)
        assert first.headers["x-ratelimit-limit"] == "3"
        assert first.headers["x-ratelimit-remaining"] == "2"
        client.get("/api/me", headers=auth)
        client.get("/api/me", headers=auth)
        blocked = client.get("/api/me", headers=auth)
    application.state.engine.dispose()
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert blocked.headers["x-ratelimit-remaining"] == "0"


def test_api_limit_is_per_key(make_settings):
    application, auth = _limited_app(make_settings, rate_limit_api_per_minute=1)
    with application.state.sessionmaker() as session:
        _, other = create_api_key(session, "other")
    with TestClient(application) as client:
        assert client.get("/api/me", headers=auth).status_code == 200
        assert client.get("/api/me", headers=auth).status_code == 429
        assert client.get("/api/me", headers={"X-API-Key": other}).status_code == 200
    application.state.engine.dispose()


def test_redirect_rate_limit_by_ip(make_settings):
    application, auth = _limited_app(make_settings, rate_limit_redirect_per_minute=2)
    with TestClient(application) as client:
        code = client.post("/api/links", json={"url": "https://e.com"}, headers=auth).json()["code"]
        assert client.get(f"/{code}", follow_redirects=False).status_code == 302
        assert client.get(f"/{code}/qr.svg").status_code == 200
        assert client.get(f"/{code}", follow_redirects=False).status_code == 429
    application.state.engine.dispose()


def test_redirect_limit_uses_forwarded_ip_when_trusted(make_settings):
    application, auth = _limited_app(
        make_settings, rate_limit_redirect_per_minute=1, trust_proxy_headers=True
    )
    with TestClient(application) as client:
        code = client.post("/api/links", json={"url": "https://e.com"}, headers=auth).json()["code"]
        assert (
            client.get(
                f"/{code}", headers={"X-Forwarded-For": "198.51.100.1"}, follow_redirects=False
            ).status_code
            == 302
        )
        assert (
            client.get(
                f"/{code}", headers={"X-Forwarded-For": "198.51.100.2"}, follow_redirects=False
            ).status_code
            == 302
        )
        assert (
            client.get(
                f"/{code}", headers={"X-Forwarded-For": "198.51.100.1"}, follow_redirects=False
            ).status_code
            == 429
        )
    application.state.engine.dispose()


def test_a_visitor_cannot_get_round_the_limit_with_a_made_up_address(make_settings):
    """The proxy adds the real address after whatever the visitor sent."""
    application, auth = _limited_app(
        make_settings, rate_limit_redirect_per_minute=2, trust_proxy_headers=True
    )
    with TestClient(application) as client:
        code = client.post("/api/links", json={"url": "https://e.com"}, headers=auth).json()["code"]
        answers = [
            client.get(
                f"/{code}", headers={"X-Forwarded-For": f"10.9.8.{i}, 198.51.100.1"}, follow_redirects=False
            ).status_code
            for i in range(4)
        ]
        assert answers == [302, 302, 429, 429]
        assert client.get(f"/api/links/{code}/stats", headers=auth).json()["unique_visitors"] == 1
    application.state.engine.dispose()
