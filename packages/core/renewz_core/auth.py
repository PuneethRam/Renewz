"""Signed, expiring tokens for employer and reviewer login (architecture §8).

Stateless HMAC tokens: `<purpose>.<subject>.<expiry>.<signature>`. A magic-link
login token (short-lived) is exchanged for a session token. The identity provider
(email magic link vs Clerk/Auth.js) is decided at hosting time; this module is the
seam it replaces. Candidates never use these tokens; they use invitation links.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Literal

from renewz_core.settings import Settings

Purpose = Literal["login", "session"]
_DEV_SECRET = "renewz-local-dev-only-session-secret"  # gitleaks:allow (local/test only; not a secret)


class InvalidToken(Exception):
    pass


def _secret(settings: Settings) -> bytes:
    if settings.session_secret is not None:
        return settings.session_secret.get_secret_value().encode()
    if settings.is_dev:
        return _DEV_SECRET.encode()
    raise RuntimeError("RENEWZ_SESSION_SECRET must be set outside local/test")


def _sign(secret: bytes, payload: str) -> str:
    mac = hmac.new(secret, payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def issue(settings: Settings, purpose: Purpose, subject: str, *, now: float | None = None) -> str:
    ttl = settings.login_token_ttl_s if purpose == "login" else settings.session_ttl_s
    expiry = int((now if now is not None else time.time()) + ttl)
    payload = f"{purpose}.{subject}.{expiry}"
    return f"{payload}.{_sign(_secret(settings), payload)}"


def verify(settings: Settings, purpose: Purpose, token: str, *, now: float | None = None) -> str:
    """Return the subject, or raise `InvalidToken`."""
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != purpose:
        raise InvalidToken("malformed token")
    payload, sig = ".".join(parts[:3]), parts[3]
    if not hmac.compare_digest(sig, _sign(_secret(settings), payload)):
        raise InvalidToken("bad signature")
    try:
        expiry = int(parts[2])
    except ValueError:
        raise InvalidToken("malformed expiry") from None
    if expiry < (now if now is not None else time.time()):
        raise InvalidToken("expired")
    return parts[1]


def hash_invite_token(token: str) -> str:
    """Only the hash of a candidate invitation token is stored."""
    return hashlib.sha256(token.encode()).hexdigest()
