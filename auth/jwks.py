"""Bounded Cognito JWKS providers with explicit offline and refresh contracts."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import requests

from config import Settings


class JwksProviderError(ValueError):
    """Trusted signing keys could not be obtained or validated."""


class JwksProvider(Protocol):
    def get_key(self, kid: str) -> Mapping[str, Any] | None: ...


class Clock(Protocol):
    def now(self) -> float: ...


class JwksHttpTransport(Protocol):
    def get(self, url: str, *, timeout_seconds: int, max_bytes: int) -> JwksHttpResponse: ...


@dataclass(frozen=True, slots=True)
class JwksHttpResponse:
    status_code: int
    body: bytes


class SystemClock:
    def now(self) -> float:
        return time.monotonic()


class RequestsJwksTransport:
    """Explicit HTTPS transport with certificate verification and bounded reads."""

    def get(self, url: str, *, timeout_seconds: int, max_bytes: int) -> JwksHttpResponse:
        if not url.startswith("https://"):
            raise JwksProviderError("JWKS refresh failed.")
        try:
            with requests.get(
                url,
                timeout=(timeout_seconds, timeout_seconds),
                verify=True,
                allow_redirects=False,
                stream=True,
            ) as response:
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_content(chunk_size=8_192):
                    size += len(chunk)
                    if size > max_bytes:
                        raise JwksProviderError("JWKS refresh failed.")
                    chunks.append(chunk)
                return JwksHttpResponse(status_code=response.status_code, body=b"".join(chunks))
        except (requests.RequestException, JwksProviderError) as exc:
            raise JwksProviderError("JWKS refresh failed.") from exc


_REGION = re.compile(r"^[a-z]{2}-[a-z]+-\d+$")
_POOL = re.compile(r"^[a-z]{2}-[a-z]+-\d+_[A-Za-z0-9]+$")


def cognito_jwks_url(region: str, user_pool_id: str) -> str:
    """Build the only permitted JWKS URL from validated Cognito identifiers."""
    if (
        not isinstance(region, str)
        or not isinstance(user_pool_id, str)
        or not _REGION.fullmatch(region)
        or not _POOL.fullmatch(user_pool_id)
        or not user_pool_id.startswith(f"{region}_")
    ):
        raise JwksProviderError("Invalid Cognito JWKS configuration.")
    return f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}/.well-known/jwks.json"


class StaticJwksProvider:
    """Injected trusted keys for offline tests or explicit deployment configuration."""

    def __init__(self, jwks: Mapping[str, Any], *, max_keys: int = 10) -> None:
        self._keys = _index_jwks(jwks, max_keys=max_keys)

    def get_key(self, kid: str) -> Mapping[str, Any] | None:
        key = self._keys.get(kid)
        return dict(key) if key is not None else None


class RotatingJwksProvider:
    """Lazily refreshes only the validated Cognito endpoint and fails closed."""

    def __init__(
        self,
        *,
        settings: Settings,
        transport: JwksHttpTransport,
        clock: Clock | None = None,
    ) -> None:
        if not settings.auth_enabled or not settings.cognito_jwks_refresh_enabled:
            raise JwksProviderError("JWKS refresh is disabled.")
        self._url = cognito_jwks_url(settings.cognito_region, settings.cognito_user_pool_id)
        self._transport = transport
        self._clock = clock or SystemClock()
        self._timeout_seconds = settings.cognito_jwks_timeout_seconds
        self._cache_seconds = settings.cognito_jwks_cache_seconds
        self._min_refresh_seconds = settings.cognito_jwks_min_refresh_seconds
        self._max_keys = settings.cognito_jwks_max_keys
        self._max_bytes = settings.cognito_jwks_max_bytes
        self._keys: dict[str, Mapping[str, Any]] = {}
        self._expires_at = 0.0
        self._last_refresh_at = -float("inf")
        self._lock = threading.Lock()

    @property
    def url(self) -> str:
        return self._url

    def get_key(self, kid: str) -> Mapping[str, Any] | None:
        if not isinstance(kid, str) or not kid or len(kid) > 256:
            return None
        now = self._clock.now()
        with self._lock:
            cached = self._keys.get(kid)
            if cached is not None and now < self._expires_at:
                return dict(cached)
            if now - self._last_refresh_at < self._min_refresh_seconds:
                return None
            self._last_refresh_at = now
            try:
                response = self._transport.get(
                    self._url,
                    timeout_seconds=self._timeout_seconds,
                    max_bytes=self._max_bytes,
                )
            except Exception as exc:
                raise JwksProviderError("JWKS refresh failed.") from exc
            try:
                if (
                    not isinstance(response, JwksHttpResponse)
                    or response.status_code != 200
                    or len(response.body) > self._max_bytes
                ):
                    raise JwksProviderError("JWKS refresh failed.")
                decoded = json.loads(response.body.decode("utf-8"))
                keys = _index_jwks(decoded, max_keys=self._max_keys)
            except (UnicodeDecodeError, json.JSONDecodeError, JwksProviderError, ValueError) as exc:
                raise JwksProviderError("JWKS refresh failed.") from exc
            self._keys = keys
            self._expires_at = now + self._cache_seconds
            key = self._keys.get(kid)
            return dict(key) if key is not None else None


def _index_jwks(jwks: Mapping[str, Any], *, max_keys: int) -> dict[str, Mapping[str, Any]]:
    keys = jwks.get("keys") if isinstance(jwks, Mapping) else None
    if not isinstance(keys, list) or not 1 <= len(keys) <= max_keys:
        raise JwksProviderError("Invalid trusted JWKS configuration.")
    indexed: dict[str, Mapping[str, Any]] = {}
    for key in keys:
        if not isinstance(key, dict):
            raise JwksProviderError("Invalid trusted JWKS configuration.")
        kid = key.get("kid")
        if (
            not isinstance(kid, str)
            or not kid
            or len(kid) > 256
            or kid in indexed
            or key.get("kty") != "RSA"
            or key.get("alg") != "RS256"
            or key.get("use") != "sig"
            or not isinstance(key.get("n"), str)
            or not isinstance(key.get("e"), str)
        ):
            raise JwksProviderError("Invalid trusted JWKS configuration.")
        indexed[kid] = dict(key)
    return indexed
