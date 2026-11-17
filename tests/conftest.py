from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from retroradar.config import Settings
from retroradar.db import make_engine, make_session_factory
from retroradar.migrate import upgrade
from retroradar.security import hash_password

TEST_PASSWORD = "correct horse battery"
_PASSWORD_HASH = hash_password(TEST_PASSWORD)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        secret_key=SecretStr("x" * 48),
        password_hash=SecretStr(_PASSWORD_HASH),
    )


@pytest.fixture
def migrated(settings) -> Settings:
    upgrade(settings)
    return settings


@pytest.fixture
def session_factory(migrated):
    engine = make_engine(migrated)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
def client(migrated):
    from retroradar.web.app import create_app

    app = create_app(migrated)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token in page"
    return match.group(1)


@pytest.fixture
def logged_in(client):
    token = csrf_from(client.get("/login").text)
    resp = client.post(
        "/login", data={"password": TEST_PASSWORD, "csrf_token": token}, follow_redirects=False
    )
    assert resp.status_code == 303
    return client
