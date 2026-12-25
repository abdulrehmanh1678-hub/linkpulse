import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import cli
from app.config import Settings
from app.main import create_app


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_root_redirects_to_dashboard(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/dashboard"


def test_dashboard_served_with_csp(client):
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "LinkPulse dashboard" in response.text
    csp = response.headers["content-security-policy"]
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_dashboard_assets(client):
    for path, kind in [
        ("/static/dashboard.js", "javascript"),
        ("/static/dashboard.css", "css"),
        ("/static/favicon.svg", "svg"),
    ]:
        response = client.get(path)
        assert response.status_code == 200
        assert kind in response.headers["content-type"]


def test_openapi_lists_routes(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/links" in paths
    assert "/api/links/{code}/stats" in paths
    assert "/{code}/qr.png" in paths


def test_in_memory_sqlite_works(make_settings):
    application = create_app(make_settings(database_url="sqlite://"))
    with TestClient(application) as client:
        assert client.get("/health").status_code == 200
    application.state.engine.dispose()


def test_bootstrap_key(make_settings):
    key = "lp_bootstrap_key_for_tests_0123456789"
    application = create_app(make_settings(bootstrap_api_key=key))
    # Creating the app again must not duplicate the key.
    create_app(make_settings(bootstrap_api_key=key)).state.engine.dispose()
    with TestClient(application) as client:
        me = client.get("/api/me", headers={"X-API-Key": key})
    application.state.engine.dispose()
    assert me.status_code == 200
    assert me.json()["name"] == "bootstrap"


@pytest.mark.parametrize("bad", ["short", "nokeyprefix_but_long_enough_value_here"])
def test_bootstrap_key_validation(make_settings, bad):
    with pytest.raises(ValueError, match="BOOTSTRAP_API_KEY"):
        create_app(make_settings(bootstrap_api_key=bad))


def test_cli_key_lifecycle(monkeypatch, database_url, capsys):
    monkeypatch.setenv("DATABASE_URL", database_url)
    assert cli.main(["list-keys"]) == 0
    assert "No API keys yet." in capsys.readouterr().out

    assert cli.main(["create-key", "ci bot"]) == 0
    out = capsys.readouterr().out
    raw = out.strip().splitlines()[-1]
    assert raw.startswith("lp_")

    assert cli.main(["list-keys"]) == 0
    listing = capsys.readouterr().out
    prefix = listing.split("...")[0]
    assert "active" in listing and "ci bot" in listing

    assert cli.main(["revoke-key", prefix]) == 0
    assert "Revoked" in capsys.readouterr().out
    assert cli.main(["list-keys"]) == 0
    assert "revoked" in capsys.readouterr().out

    assert cli.main(["revoke-key", "lp_nothere"]) == 1
    assert "found 0" in capsys.readouterr().err


def test_a_public_site_does_not_start_with_a_salt_from_the_repository(make_settings):
    root = Path(__file__).parent.parent
    printed = {
        Settings.model_fields["ip_hash_salt"].default,
        re.search(r"^IP_HASH_SALT=(\S+)", (root / ".env.example").read_text(), re.M)[1],
        re.search(r"IP_HASH_SALT:-([^}]+)", (root / "docker-compose.yml").read_text())[1],
    }
    assert len(printed) == 3
    for salt in printed:
        with pytest.raises(ValidationError, match="Make your own") as error:
            make_settings(ip_hash_salt=salt, base_url="https://go.example.com", bootstrap_api_key="lp_mine")
        assert "lp_mine" not in str(error.value)
        assert make_settings(ip_hash_salt=salt, base_url="http://localhost:8000").ip_hash_salt == salt
