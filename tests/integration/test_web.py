import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.conftest import csrf_from


def test_pages_require_login(client):
    for path in ("/", "/sources"):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"


def test_htmx_requests_get_hx_redirect(client):
    resp = client.get("/jobs/table", headers={"HX-Request": "true"})
    assert resp.status_code == 401
    assert resp.headers["HX-Redirect"] == "/login"


def test_wrong_password_is_rejected(client):
    token = csrf_from(client.get("/login").text)
    resp = client.post("/login", data={"password": "nope", "csrf_token": token})
    assert resp.status_code == 401
    assert "Wrong password" in resp.text


def test_login_without_csrf_is_forbidden(client):
    client.get("/login")
    resp = client.post("/login", data={"password": "whatever"})
    assert resp.status_code == 403


def test_dashboard_after_login(logged_in):
    resp = logged_in.get("/")
    assert resp.status_code == 200
    assert "No listings yet" in resp.text
    assert "Worker has never run" in resp.text  # worker status is shown honestly
    assert "DEMO DATABASE" not in resp.text


def test_ping_worker_requires_csrf_and_enqueues(logged_in):
    assert logged_in.post("/jobs/ping").status_code == 403
    token = csrf_from(logged_in.get("/sources").text)
    resp = logged_in.post("/jobs/ping", headers={"X-CSRF-Token": token, "HX-Request": "true"})
    assert resp.status_code == 200
    assert "PENDING" in resp.text and 'hx-trigger="every 2s"' in resp.text


def test_logout(logged_in):
    token = csrf_from(logged_in.get("/").text)
    logged_in.post("/logout", data={"csrf_token": token})
    assert logged_in.get("/", follow_redirects=False).status_code == 303


def test_security_headers(client):
    resp = client.get("/login")
    assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_scripts_served_as_javascript(client):
    # With nosniff, a text/plain script (Windows registry default) is refused and htmx never loads.
    resp = client.get("/static/js/htmx.min.js")
    assert resp.headers["content-type"].startswith("text/javascript")
    # Versioned URL, so a browser that cached the bad type fetches a fresh copy instead of revalidating it.
    assert re.search(r'src="/static/js/htmx\.min\.js\?v=[0-9a-f]+"', client.get("/login").text)


def test_healthz_is_public(client):
    assert client.get("/healthz").json()["status"] == "ok"


def test_demo_banner(migrated, tmp_path):
    from retroradar.migrate import upgrade
    from retroradar.web.app import create_app

    demo = migrated.model_copy(update={"demo": True})
    upgrade(demo)
    app = create_app(demo)
    with TestClient(app) as c:
        assert "DEMO DATABASE" in c.get("/login").text
    app.state.engine.dispose()


def test_app_refuses_to_start_without_secret_key(migrated):
    from retroradar.web.app import create_app

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(migrated.model_copy(update={"secret_key": SecretStr("")}))


@pytest.fixture
def no_auth_client(migrated):
    from retroradar.web.app import create_app

    app = create_app(migrated.model_copy(update={"auth": False}))
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def test_auth_off_opens_pages_without_login(no_auth_client):
    resp = no_auth_client.get("/")
    assert resp.status_code == 200
    assert "Log out" not in resp.text
    assert no_auth_client.get("/login", follow_redirects=False).headers["location"] == "/"


def test_auth_off_still_requires_csrf(no_auth_client):
    assert no_auth_client.post("/sweep").status_code == 403


def test_auth_off_refuses_to_listen_on_the_network(migrated):
    from retroradar.web.app import create_app

    with pytest.raises(RuntimeError, match="RETRORADAR_AUTH=0"):
        create_app(migrated.model_copy(update={"auth": False, "host": "0.0.0.0"}))
