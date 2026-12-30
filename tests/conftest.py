import os
import tempfile

import pytest

from . import fakes

os.environ.update(fakes.start())
os.environ.update(DATABASE_URL=os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db", ADMIN_PASSWORD="admin-password-1",
                  MESSAGES_PER_MINUTE="1000", MESSAGES_PER_DAY="1000")

from fastapi.testclient import TestClient  # noqa: E402

from app import main, retrieval  # noqa: E402


@pytest.fixture(autouse=True)
def reset():
    main._attempts.clear()
    fakes.requests.clear()
    fakes.state.update(gemini_status=200, hanging=0, embedding_status=200, jobs_down=False, jobs_hiccups=0, limited_model="")
    retrieval._state["paused_until"] = 0
    yield
    assert fakes.posted == [], "post_job was called"


@pytest.fixture
def new_client():
    """Each call is a separate browser."""
    with TestClient(main.app):  # runs startup once
        yield lambda: TestClient(main.app)


@pytest.fixture
def guest(new_client):
    client = new_client()
    assert client.post("/api/auth/guest").status_code == 200
    return client


@pytest.fixture
def admin(new_client):
    client = new_client()
    assert client.post("/api/auth/login", json={"username": "admin", "password": "admin-password-1"}).status_code == 200
    return client
