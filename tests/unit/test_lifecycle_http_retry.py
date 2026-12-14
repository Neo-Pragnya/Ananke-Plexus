"""``json_request`` re-sends only requests that are safe to repeat: a create (POST) that timed out or got a 5xx is
not sent again automatically, so a lost acknowledgement reaches the operation journal instead of producing a
duplicate. No real network call is made: ``urlopen`` is replaced."""

from __future__ import annotations

import io
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from ananke.plexus.lifecycle import http_client
from ananke.plexus.lifecycle.http_client import json_request


class _Calls:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.n = 0

    def __call__(self, request: Any, timeout: float) -> Any:
        self.n += 1
        raise self.error


def _http(code: int) -> HTTPError:
    return HTTPError("https://x.example/api", code, "err", {}, io.BytesIO(b"boom"))  # type: ignore[arg-type]


def _send(
    monkeypatch: pytest.MonkeyPatch, error: Exception, method: str, **kw: Any
) -> tuple[int, dict[str, object]]:
    calls = _Calls(error)
    monkeypatch.setattr(http_client, "urlopen", calls)
    result = json_request(
        url="https://x.example/api",
        method=method,
        payload={},
        auth_header="Bearer t",
        backoff_seconds=0,
        **kw,
    )
    return calls.n, result


@pytest.mark.parametrize(
    "error", [URLError("timed out"), TimeoutError("timed out"), _http(503), _http(500)]
)
def test_post_is_not_resent_after_a_timeout_or_5xx(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    n, result = _send(monkeypatch, error, "POST")
    assert n == 1
    assert result["ok"] is False and result["attempts"] == 1


@pytest.mark.parametrize("method", ["GET", "HEAD", "PUT", "DELETE"])
def test_idempotent_methods_still_retry(monkeypatch: pytest.MonkeyPatch, method: str) -> None:
    n, result = _send(monkeypatch, URLError("timed out"), method)
    assert n == 3 and result["attempts"] == 3


def test_post_retries_when_the_caller_says_it_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    n, _ = _send(monkeypatch, _http(503), "POST", retry_safe=True)
    assert n == 3


def test_a_429_is_retried_even_for_post(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server refused before acting, so a resend cannot duplicate anything."""
    n, _ = _send(monkeypatch, _http(429), "POST")
    assert n == 3


def test_callers_choose_retry_by_safety(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from ananke.plexus.api import Ananke

    application = Ananke.open(tmp_path)
    application.init_project()
    application.configure_auth(
        remote_live_enabled="true",
        remote_live_services="jira,bitbucket,confluence",
        jira_base_url="https://jira.example.com",
        jira_email="dev@example.com",
        jira_token="token-1",
        bitbucket_base_url="https://api.bitbucket.org",
        bitbucket_workspace="acme",
        bitbucket_repo_slug="ananke",
        bitbucket_username="bb-user",
        bitbucket_app_password="bb-pass",
    )
    seen: dict[str, object] = {}

    def fake(**kwargs: Any) -> dict[str, object]:
        seen[str(kwargs["url"])] = kwargs.get("retry_safe")
        return {"ok": True, "status": 201, "body": "{}"}

    monkeypatch.setattr("ananke.plexus.lifecycle.adapters.json_request", fake)
    application.lifecycle_create_pr("T", "feature/t", "k1", mode="remote-live")
    application.lifecycle_transition_issue("P-1", "Done", "k2", mode="remote-live")
    pr = next(v for k, v in seen.items() if "pullrequests" in k)
    transition = next(v for k, v in seen.items() if "transitions" in k)
    assert pr is False  # a create: never resent automatically
    assert transition is True  # moving an issue to a named state is safe to repeat
