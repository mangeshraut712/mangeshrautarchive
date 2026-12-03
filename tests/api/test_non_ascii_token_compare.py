"""Secret comparisons must reject non-ASCII input, not raise (a 500 also leaks the secret's length)."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("VERCEL_ENV", "production")

from api.config import create_session_token, rate_limit_store, secure_compare, verify_session_token
from api.index import app
from api.integrations.integration_auth import hmac_compare
from api.routes.monitor import _tokens_match


def test_secure_compare_handles_non_ascii_and_matches_ascii():
    assert secure_compare("abc", "abc") is True
    assert secure_compare("abc", "abd") is False
    assert secure_compare("é", "e") is False
    assert secure_compare("é", "é") is True


def test_helpers_reject_non_ascii_instead_of_raising():
    assert verify_session_token("abc", "é" * 64) is False
    assert _tokens_match("é" * 6, "secret") is False
    assert hmac_compare("é", "e") is False


@pytest.fixture
def client():
    rate_limit_store.clear()
    return TestClient(app)


def test_non_ascii_session_token_header_is_rejected_cleanly(client):
    valid = create_session_token("abc")
    response = client.get(
        "/api/conversation/abc",
        headers={"x-session-token": ("é" * len(valid)).encode("latin-1")},
    )
    assert response.status_code in (401, 403)
