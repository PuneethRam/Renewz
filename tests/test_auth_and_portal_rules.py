"""Pure-function tests: signed tokens, repo URL validation, the mock draft heuristic."""

from __future__ import annotations

import json

import pytest

from renewz_core import auth
from renewz_core.candidates import normalise_repo_url
from renewz_core.errors import Invalid
from renewz_core.llm.factory import mock_role_config_draft
from renewz_core.settings import Settings

DEV = Settings(env="test")


def test_token_round_trip_and_tamper():
    tok = auth.issue(DEV, "session", "abc", now=1000)
    assert auth.verify(DEV, "session", tok, now=1001) == "abc"
    with pytest.raises(auth.InvalidToken):
        auth.verify(DEV, "login", tok, now=1001)  # wrong purpose
    with pytest.raises(auth.InvalidToken):
        auth.verify(DEV, "session", tok.replace("abc", "abd"), now=1001)
    with pytest.raises(auth.InvalidToken):
        auth.verify(DEV, "session", tok, now=1000 + DEV.session_ttl_s + 1)


def test_secret_required_outside_dev():
    with pytest.raises(RuntimeError):
        auth.issue(Settings(env="production"), "session", "abc")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/a/b", "https://github.com/a/b"),
        ("https://github.com/a-b/c.d_e.git", "https://github.com/a-b/c.d_e"),
        ("  https://github.com/a/b/ ", "https://github.com/a/b"),
    ],
)
def test_repo_url_ok(url, expected):
    assert normalise_repo_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://github.com/a",
        "https://github.com/a/b/tree/main",
        "https://github.com.evil.test/a/b",
        "https://github.com/a/..",
        "https://github.com/-a/b",
        "git@github.com:a/b.git",
        "file:///etc/passwd",
    ],
)
def test_repo_url_rejected(url):
    with pytest.raises(Invalid):
        normalise_repo_url(url)


def test_mock_draft_maps_bullets():
    weights = {"execution": 20}
    prompt = (
        f"<default_weights>{json.dumps(weights)}</default_weights>\n<job_description>\n"
        "- Build LLM features with evals\n- Talk to customers\n</job_description>"
    )
    out = mock_role_config_draft("role_config_draft", prompt, {})
    assert out["weights"] == weights
    assert "ai_leverage" in out["responsibilities"][0]["dimensions"]
    assert "product_intelligence" in out["responsibilities"][1]["dimensions"]
