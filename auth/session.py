"""Offline opaque-session and browser security contracts.

The module contains no FastAPI routes and no production persistence. A future
BFF must inject a durable, atomic repository and revalidate the bound identity
against the current authoritative membership before authorizing a request.
"""

from __future__ import annotations

import hmac
import math
import re
import secrets
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from email.utils import formatdate
from http.cookies import SimpleCookie
from typing import Protocol
from urllib.parse import urlsplit

from auth.models import AuthenticatedUser, MembershipStatus, Role


class SessionSecurityError(ValueError):
    """A sanitized session or browser-security contract failure."""


class SessionNotFoundError(SessionSecurityError):
    """The opaque session is not known to the trusted repository."""


class SessionExpiredError(SessionSecurityError):
    """The opaque session exceeded its idle or absolute lifetime."""


class SessionRevokedError(SessionSecurityError):
    """The opaque session was explicitly invalidated."""


class SessionClock(Protocol):
    def now(self) -> float: ...


class SessionRepository(Protocol):
    """Durable server-side session operations.

    The rotate operation must atomically invalidate the old identifier and
    create the new record. Touch and revoke must use conditional updates in a
    durable implementation so stale writers cannot resurrect a session. Any
    session-bound CSRF secret remains server-side with the session record.
    """

    def create(self, record: SessionRecord) -> None: ...

    def get(self, session_id: str) -> SessionRecord | None: ...

    def rotate(self, old_session_id: str, new_record: SessionRecord) -> None: ...

    def touch(self, session_id: str, *, last_seen_at: float) -> None: ...

    def revoke(self, session_id: str, *, revoked_at: float) -> None: ...


class SystemClock:
    def now(self) -> float:
        return time.time()


_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43,256}$")
_CSRF_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,256}$")
_ALLOWED_SAMESITE = frozenset({"Strict", "Lax", "None"})
AUTH_RESPONSE_HEADERS = {
    "Cache-Control": "no-store, no-cache, max-age=0, must-revalidate",
    "Pragma": "no-cache",
}


def generate_session_id() -> str:
    """Generate an opaque identifier with no embedded identity or token data."""

    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    """Generate a separate CSRF value; this is not an authentication token."""

    return secrets.token_urlsafe(32)


def validate_origin(origin: str, allowed_origins: Iterable[str]) -> str:
    """Require an exact, reviewed HTTPS origin with no path or credentials."""

    if not isinstance(origin, str) or origin not in frozenset(allowed_origins):
        raise SessionSecurityError("Origin is not allowed.")
    try:
        parsed = urlsplit(origin)
    except ValueError as exc:
        raise SessionSecurityError("Origin is not allowed.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise SessionSecurityError("Origin is not allowed.")
    return origin


def validate_csrf_token(expected: str, supplied: str) -> None:
    """Compare a session-bound CSRF token without revealing mismatch details."""

    if (
        not isinstance(expected, str)
        or not isinstance(supplied, str)
        or not _CSRF_TOKEN_PATTERN.fullmatch(expected)
        or not _CSRF_TOKEN_PATTERN.fullmatch(supplied)
        or not hmac.compare_digest(expected, supplied)
    ):
        raise SessionSecurityError("CSRF validation failed.")


@dataclass(frozen=True, slots=True)
class SessionCookiePolicy:
    """Secure host-only cookie defaults for a future BFF session."""

    name: str = "__Host-novamind_session"
    secure: bool = True
    http_only: bool = True
    same_site: str = "Lax"
    path: str = "/"
    domain: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.name, str)
            or not self.name.startswith("__Host-")
            or type(self.secure) is not bool
            or type(self.http_only) is not bool
            or not self.secure
            or not self.http_only
            or not isinstance(self.same_site, str)
            or self.same_site not in _ALLOWED_SAMESITE
            or (self.same_site == "None" and not self.secure)
            or self.path != "/"
            or self.domain is not None
        ):
            raise SessionSecurityError("Invalid session cookie policy.")


def _validate_session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not _SESSION_ID_PATTERN.fullmatch(session_id):
        raise SessionSecurityError("Invalid session identifier.")
    return session_id


def build_session_cookie(
    session_id: str,
    *,
    policy: SessionCookiePolicy | None = None,
    max_age: int | None = None,
) -> str:
    """Build a secure Set-Cookie value without a Domain attribute."""

    _validate_session_id(session_id)
    policy = policy or SessionCookiePolicy()
    if max_age is not None and (type(max_age) is not int or max_age < 0):
        raise SessionSecurityError("Invalid session cookie lifetime.")
    cookie = SimpleCookie()
    cookie[policy.name] = session_id
    morsel = cookie[policy.name]
    morsel["path"] = policy.path
    morsel["secure"] = True
    morsel["httponly"] = True
    morsel["samesite"] = policy.same_site
    if max_age is not None:
        morsel["max-age"] = str(max_age)
    return cookie.output(header="").strip()


def build_session_deletion_cookie(*, policy: SessionCookiePolicy | None = None) -> str:
    """Expire the host-only session cookie during logout."""

    policy = policy or SessionCookiePolicy()
    cookie = SimpleCookie()
    cookie[policy.name] = ""
    morsel = cookie[policy.name]
    morsel["path"] = policy.path
    morsel["secure"] = True
    morsel["httponly"] = True
    morsel["samesite"] = policy.same_site
    morsel["max-age"] = "0"
    morsel["expires"] = formatdate(0, usegmt=True)
    return cookie.output(header="").strip()


@dataclass(frozen=True, slots=True)
class SessionBinding:
    """Server-owned identity and authorization snapshot bound to a session."""

    subject: str
    issuer: str
    tenant_id: str
    owner_id: str
    roles: frozenset[Role]

    @classmethod
    def from_user(cls, user: AuthenticatedUser) -> SessionBinding:
        if (
            not isinstance(user, AuthenticatedUser)
            or user.principal.authenticated is not True
            or user.membership.status is not MembershipStatus.ACTIVE
            or not isinstance(user.identity.subject, str)
            or not user.identity.subject.strip()
            or not isinstance(user.identity.issuer, str)
            or not user.identity.issuer.strip()
            or not isinstance(user.membership.tenant_id, str)
            or not user.membership.tenant_id.strip()
            or not isinstance(user.membership.owner_id, str)
            or not user.membership.owner_id.strip()
            or user.membership.tenant_id not in user.membership.tenant_scopes
            or not user.identity.roles
            or len(user.identity.roles) != 1
            or any(not isinstance(role, Role) for role in user.identity.roles)
        ):
            raise SessionSecurityError("Authenticated user cannot be bound.")
        return cls(
            subject=user.identity.subject,
            issuer=user.identity.issuer,
            tenant_id=user.membership.tenant_id,
            owner_id=user.membership.owner_id,
            roles=frozenset(user.identity.roles),
        )

    def matches_user(self, user: AuthenticatedUser) -> bool:
        try:
            return self == self.from_user(user)
        except SessionSecurityError:
            return False


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """A server-side opaque session record with no browser authentication token."""

    session_id: str
    binding: SessionBinding | None
    created_at: float
    last_seen_at: float
    absolute_expires_at: float
    revoked_at: float | None = None
    csrf_token: str | None = None

    def __post_init__(self) -> None:
        _validate_session_id(self.session_id)
        if (
            type(self.created_at) not in {int, float}
            or type(self.last_seen_at) not in {int, float}
            or type(self.absolute_expires_at) not in {int, float}
            or not math.isfinite(self.created_at)
            or not math.isfinite(self.last_seen_at)
            or not math.isfinite(self.absolute_expires_at)
            or self.last_seen_at < self.created_at
            or self.absolute_expires_at <= self.created_at
            or (self.binding is not None and not isinstance(self.binding, SessionBinding))
            or (
                self.revoked_at is not None
                and (type(self.revoked_at) not in {int, float} or not math.isfinite(self.revoked_at))
            )
            or (
                self.csrf_token is not None
                and (
                    not isinstance(self.csrf_token, str) or not _CSRF_TOKEN_PATTERN.fullmatch(self.csrf_token)
                )
            )
        ):
            raise SessionSecurityError("Invalid session record.")

    def is_idle_expired(self, now: float, idle_timeout_seconds: int) -> bool:
        if type(now) not in {int, float} or not math.isfinite(now):
            raise SessionSecurityError("Invalid session clock.")
        return now >= self.last_seen_at + idle_timeout_seconds

    def is_absolute_expired(self, now: float) -> bool:
        if type(now) not in {int, float} or not math.isfinite(now):
            raise SessionSecurityError("Invalid session clock.")
        return now >= self.absolute_expires_at


class SessionService:
    """Pure session-domain orchestration over an injected repository."""

    def __init__(
        self,
        *,
        repository: SessionRepository,
        clock: SessionClock | None = None,
        idle_timeout_seconds: int = 900,
        absolute_timeout_seconds: int = 28_800,
        session_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if (
            type(idle_timeout_seconds) is not int
            or type(absolute_timeout_seconds) is not int
            or not 60 <= idle_timeout_seconds <= 86_400
            or not idle_timeout_seconds <= absolute_timeout_seconds <= 604_800
        ):
            raise ValueError("Session lifetime is outside the permitted range.")
        self._repository = repository
        self._clock = clock or SystemClock()
        self._idle_timeout_seconds = idle_timeout_seconds
        self._absolute_timeout_seconds = absolute_timeout_seconds
        self._session_id_factory = session_id_factory or generate_session_id

    def create_pending(self, *, now: float | None = None) -> SessionRecord:
        """Create an unbound pre-auth record for transaction correlation only."""

        timestamp = self._timestamp(now)
        record = self._new_record(binding=None, now=timestamp)
        self._repository.create(record)
        return record

    def create_for_user(
        self,
        user: AuthenticatedUser,
        *,
        now: float | None = None,
    ) -> SessionRecord:
        binding = SessionBinding.from_user(user)
        record = self._new_record(
            binding=binding,
            csrf_token=generate_csrf_token(),
            now=self._timestamp(now),
        )
        self._repository.create(record)
        return record

    def rotate_after_login(
        self,
        old_session_id: str,
        user: AuthenticatedUser,
        *,
        now: float | None = None,
    ) -> SessionRecord:
        """Atomically replace an unbound pre-auth record after successful login."""

        old_session_id = _validate_session_id(old_session_id)
        old_record = self._repository.get(old_session_id)
        if old_record is None:
            raise SessionNotFoundError("Session is not available.")
        if not isinstance(old_record, SessionRecord) or old_record.session_id != old_session_id:
            raise SessionSecurityError("Session is not available.")
        timestamp = self._timestamp(now)
        if (
            old_record.binding is not None
            or old_record.revoked_at is not None
            or old_record.is_idle_expired(timestamp, self._idle_timeout_seconds)
            or old_record.is_absolute_expired(timestamp)
        ):
            raise SessionSecurityError("Session rotation is not permitted.")
        new_record = self._new_record(
            binding=SessionBinding.from_user(user),
            csrf_token=generate_csrf_token(),
            now=timestamp,
        )
        self._repository.rotate(old_session_id, new_record)
        return new_record

    def load(self, session_id: str, *, now: float | None = None) -> SessionRecord:
        """Load an active server-side session without extending its activity."""

        session_id = _validate_session_id(session_id)
        return self._load_active(session_id, timestamp=self._timestamp(now))

    def require_bound_user(
        self,
        session_id: str,
        user: AuthenticatedUser,
        *,
        now: float | None = None,
    ) -> SessionRecord:
        """Validate a trusted binding before extending authenticated activity."""

        session_id = _validate_session_id(session_id)
        timestamp = self._timestamp(now)
        record = self._validate_bound_user(session_id, user, timestamp=timestamp)
        self._repository.touch(session_id, last_seen_at=timestamp)
        return replace(record, last_seen_at=timestamp)

    def validate_bound_user(
        self,
        session_id: str,
        user: AuthenticatedUser,
        *,
        now: float | None = None,
    ) -> SessionRecord:
        """Validate an active trusted binding without extending activity."""

        session_id = _validate_session_id(session_id)
        return self._validate_bound_user(session_id, user, timestamp=self._timestamp(now))

    def _validate_bound_user(
        self,
        session_id: str,
        user: AuthenticatedUser,
        *,
        timestamp: float,
    ) -> SessionRecord:
        record = self._load_active(session_id, timestamp=timestamp)
        if record.binding is None or not record.binding.matches_user(user):
            raise SessionSecurityError("Session identity does not match.")
        return record

    def _load_active(self, session_id: str, *, timestamp: float) -> SessionRecord:
        record = self._repository.get(session_id)
        if record is None:
            raise SessionNotFoundError("Session is not available.")
        if not isinstance(record, SessionRecord) or record.session_id != session_id:
            raise SessionSecurityError("Session is not available.")
        if timestamp < record.created_at:
            raise SessionSecurityError("Session clock is invalid.")
        if record.revoked_at is not None:
            raise SessionRevokedError("Session is not available.")
        if record.is_idle_expired(timestamp, self._idle_timeout_seconds) or record.is_absolute_expired(
            timestamp
        ):
            self._repository.revoke(session_id, revoked_at=timestamp)
            raise SessionExpiredError("Session is not available.")
        return record

    def revoke(self, session_id: str, *, now: float | None = None) -> None:
        session_id = _validate_session_id(session_id)
        self._repository.revoke(session_id, revoked_at=self._timestamp(now))

    def _new_record(
        self,
        *,
        binding: SessionBinding | None,
        now: float,
        csrf_token: str | None = None,
    ) -> SessionRecord:
        session_id = _validate_session_id(self._session_id_factory())
        return SessionRecord(
            session_id=session_id,
            binding=binding,
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=now + self._absolute_timeout_seconds,
            csrf_token=csrf_token,
        )

    def _timestamp(self, now: float | None) -> float:
        timestamp = self._clock.now() if now is None else now
        if type(timestamp) not in {int, float} or not math.isfinite(timestamp):
            raise SessionSecurityError("Invalid session clock.")
        return timestamp
