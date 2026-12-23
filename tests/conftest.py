import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.config import Settings
from app.main import create_app
from app.models import Base
from app.security import create_api_key

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture
def database_url(tmp_path):
    if TEST_DATABASE_URL:
        engine = create_engine(TEST_DATABASE_URL)
        Base.metadata.drop_all(engine)
        engine.dispose()
        yield TEST_DATABASE_URL
        engine = create_engine(TEST_DATABASE_URL)
        Base.metadata.drop_all(engine)
        engine.dispose()
    else:
        yield f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def make_settings(database_url):
    def _make(**overrides) -> Settings:
        values = {
            "database_url": database_url,
            "base_url": "https://lp.test",
            "ip_hash_salt": "test-salt",
            "rate_limit_api_per_minute": 1000,
            "rate_limit_redirect_per_minute": 1000,
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return _make


@pytest.fixture
def settings(make_settings):
    return make_settings()


@pytest.fixture
def app(settings):
    application = create_app(settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db(app):
    with app.state.sessionmaker() as session:
        yield session


@pytest.fixture
def api_key(db):
    _, raw = create_api_key(db, "tests")
    return raw


@pytest.fixture
def auth(api_key):
    return {"X-API-Key": api_key}


@pytest.fixture
def other_auth(db):
    _, raw = create_api_key(db, "someone else")
    return {"X-API-Key": raw}


@pytest.fixture
def make_link(client, auth):
    def _make(**payload):
        payload.setdefault("url", "https://example.com/page")
        response = client.post("/api/links", json=payload, headers=auth)
        assert response.status_code == 201, response.text
        return response.json()

    return _make
