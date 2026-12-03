"""Secret comparisons must reject non-ASCII input, not raise (a 500 also leaks the secret's length)."""

import os
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("VERCEL_ENV", "production")

from api.config import create_session_token, rate_limit_store, secure_compare, verify_session_token
from api.index import app
from api.integrations.integration_auth import hmac_compare
from api.routes import integrations, realtime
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


def test_mint_signature_comparison(monkeypatch):
    monkeypatch.setattr(realtime, "_consumed_nonces", {})
    monkeypatch.setattr(realtime, "_mint_nonces", {})
    token = realtime._issue_mint_token()
    prefix, _ = token.rsplit(".", 1)
    assert not realtime._consume_mint_token(f"{prefix}.invalid")
    assert realtime._consume_mint_token(token)


def test_calendar_webhook_checks_registered_credentials(client, monkeypatch):
    monkeypatch.setattr(integrations, "integration_is_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(integrations, "fetch_sync_state", AsyncMock(return_value={
        "channel_id": "example", "channel_token": "fixture",
    }))
    sync = AsyncMock()
    monkeypatch.setattr(integrations, "sync_google_calendar_availability", sync)
    headers = {"X-Goog-Channel-ID": "example", "X-Goog-Channel-Token": "fixture"}
    for key in headers:
        response = client.post("/api/calendar/webhook/google", headers={**headers, key: "invalid"})
        assert response.status_code == 403
    sync.assert_not_awaited()
    assert client.post("/api/calendar/webhook/google", headers=headers).status_code == 200
    sync.assert_awaited_once()
