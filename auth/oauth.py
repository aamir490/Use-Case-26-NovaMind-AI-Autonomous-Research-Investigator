"""Offline OAuth Authorization Code + PKCE security primitives.

This module deliberately stops before authorization-code exchange. It provides
the state, nonce, PKCE, redirect, expiry, and single-use transaction contracts
that a future trusted Cognito OIDC boundary must use.
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
import secrets
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit


class OAuthSecurityError(ValueError):
    """A sanitized OAuth transaction or callback validation failure."""


class OAuthCallbackError(OAuthSecurityError):
    """The authorization callback cannot be accepted safely."""


class OAuthTransactionStore(Protocol):
    """Atomic server-side transaction storage boundary."""

    def put(self, transaction: OAuthTransaction) -> None: ...

    def consume(self, state: str) -> OAuthTransaction | None: ...


class OAuthClock(Protocol):
    def now(self) -> float: ...


class SystemClock:
    def now(self) -> float:
        return time.time()


_STATE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,256}$")
_CODE_VERIFIER_PATTERN = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


def generate_state() -> str:
    """Generate an unpredictable, URL-safe, one-time transaction state."""

    return secrets.token_urlsafe(32)


def generate_nonce() -> str:
    """Generate an unpredictable OIDC nonce for a future ID-token boundary."""

    return secrets.token_urlsafe(32)


def generate_code_verifier() -> str:
    """Generate an RFC 7636-compliant S256 code verifier."""

    return secrets.token_urlsafe(64)


def create_code_challenge(code_verifier: str) -> str:
    """Return the RFC 7636 S256 challenge without padding."""

    if not isinstance(code_verifier, str) or not _CODE_VERIFIER_PATTERN.fullmatch(code_verifier):
        raise OAuthSecurityError("Invalid PKCE code verifier.")
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def validate_redirect_uri(
    redirect_uri: str,
    allowed_redirect_uris: Iterable[str],
    *,
    allow_insecure_localhost: bool = False,
) -> str:
    """Require exact membership in a reviewed HTTPS redirect-URI allowlist."""

    if not isinstance(redirect_uri, str) or not redirect_uri:
        raise OAuthSecurityError("Invalid redirect URI.")
    allowed = frozenset(allowed_redirect_uris)
    if redirect_uri not in allowed:
        raise OAuthSecurityError("Invalid redirect URI.")
    try:
        parsed = urlsplit(redirect_uri)
    except ValueError as exc:
        raise OAuthSecurityError("Invalid redirect URI.") from exc
    if (
        not parsed.netloc
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path == ""
    ):
        raise OAuthSecurityError("Invalid redirect URI.")
    if parsed.scheme != "https":
        is_localhost = parsed.scheme == "http" and parsed.hostname in {
            "localhost",
            "127.0.0.1",
            "::1",
        }
        if not (allow_insecure_localhost and is_localhost):
            raise OAuthSecurityError("Invalid redirect URI.")
    return redirect_uri


@dataclass(frozen=True, slots=True)
class OAuthTransaction:
    """Server-side state required to complete one authorization attempt."""

    state: str
    nonce: str
    code_verifier: str
    redirect_uri: str
    created_at: float
    expires_at: float

    def __post_init__(self) -> None:
        if (
            not isinstance(self.state, str)
            or not isinstance(self.nonce, str)
            or not _STATE_PATTERN.fullmatch(self.state)
            or not _STATE_PATTERN.fullmatch(self.nonce)
        ):
            raise OAuthSecurityError("Invalid OAuth transaction.")
        if not isinstance(self.code_verifier, str) or not _CODE_VERIFIER_PATTERN.fullmatch(
            self.code_verifier
        ):
            raise OAuthSecurityError("Invalid OAuth transaction.")
        if not isinstance(self.redirect_uri, str) or not self.redirect_uri:
            raise OAuthSecurityError("Invalid OAuth transaction.")
        if (
            type(self.created_at) not in {int, float}
            or type(self.expires_at) not in {int, float}
            or not math.isfinite(self.created_at)
            or not math.isfinite(self.expires_at)
            or self.expires_at <= self.created_at
        ):
            raise OAuthSecurityError("Invalid OAuth transaction.")

    def is_expired(self, now: float) -> bool:
        if type(now) not in {int, float} or not math.isfinite(now):
            raise OAuthSecurityError("Invalid OAuth transaction clock.")
        return now >= self.expires_at


@dataclass(frozen=True, slots=True)
class OAuthAuthorizationRequest:
    """Safe values that may be sent to the Cognito authorization endpoint."""

    state: str
    nonce: str
    code_challenge: str
    redirect_uri: str
    code_challenge_method: str = "S256"


class OAuthTransactionManager:
    """Create and consume one-time OAuth transactions through an injected store."""

    def __init__(
        self,
        *,
        store: OAuthTransactionStore,
        allowed_redirect_uris: Iterable[str],
        clock: OAuthClock | None = None,
        transaction_ttl_seconds: int = 300,
        allow_insecure_localhost: bool = False,
    ) -> None:
        if type(transaction_ttl_seconds) is not int or not 30 <= transaction_ttl_seconds <= 900:
            raise ValueError("OAuth transaction TTL is outside the permitted range.")
        self._store = store
        self._allowed_redirect_uris = frozenset(allowed_redirect_uris)
        if not self._allowed_redirect_uris:
            raise ValueError("At least one redirect URI is required.")
        for redirect_uri in self._allowed_redirect_uris:
            validate_redirect_uri(
                redirect_uri,
                self._allowed_redirect_uris,
                allow_insecure_localhost=allow_insecure_localhost,
            )
        self._clock = clock or SystemClock()
        self._transaction_ttl_seconds = transaction_ttl_seconds
        self._allow_insecure_localhost = allow_insecure_localhost

    def begin(self, redirect_uri: str) -> OAuthAuthorizationRequest:
        redirect_uri = validate_redirect_uri(
            redirect_uri,
            self._allowed_redirect_uris,
            allow_insecure_localhost=self._allow_insecure_localhost,
        )
        now = self._clock.now()
        state = generate_state()
        nonce = generate_nonce()
        code_verifier = generate_code_verifier()
        transaction = OAuthTransaction(
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            redirect_uri=redirect_uri,
            created_at=now,
            expires_at=now + self._transaction_ttl_seconds,
        )
        try:
            self._store.put(transaction)
        except Exception as exc:
            raise OAuthSecurityError("OAuth transaction is unavailable.") from exc
        return OAuthAuthorizationRequest(
            state=state,
            nonce=nonce,
            code_challenge=create_code_challenge(code_verifier),
            redirect_uri=redirect_uri,
        )

    def consume_callback(
        self,
        *,
        state: str,
        redirect_uri: str,
        code: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        error_uri: str | None = None,
    ) -> OAuthTransaction:
        if not isinstance(state, str) or not _STATE_PATTERN.fullmatch(state):
            raise OAuthCallbackError("OAuth callback validation failed.")
        try:
            transaction = self._store.consume(state)
        except Exception as exc:
            raise OAuthCallbackError("OAuth callback validation failed.") from exc
        if not isinstance(transaction, OAuthTransaction):
            raise OAuthCallbackError("OAuth callback validation failed.")
        if transaction.state != state:
            raise OAuthCallbackError("OAuth callback validation failed.")
        now = self._clock.now()
        if transaction.is_expired(now):
            raise OAuthCallbackError("OAuth callback validation failed.")
        try:
            redirect_uri = validate_redirect_uri(
                redirect_uri,
                self._allowed_redirect_uris,
                allow_insecure_localhost=self._allow_insecure_localhost,
            )
        except OAuthSecurityError as exc:
            raise OAuthCallbackError("OAuth callback validation failed.") from exc
        if transaction.redirect_uri != redirect_uri:
            raise OAuthCallbackError("OAuth callback validation failed.")
        if error is not None or error_description is not None or error_uri is not None:
            raise OAuthCallbackError("OAuth authorization was not completed.")
        if not isinstance(code, str) or not code.strip() or len(code) > 4_096:
            raise OAuthCallbackError("OAuth callback validation failed.")
        return transaction
