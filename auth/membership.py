"""Persistent membership repository contract for future trusted data stores."""

from __future__ import annotations

from typing import Protocol

from auth.models import TenantMembership


class MembershipRepository(Protocol):
    """Look up active authorization data by verified subject and Cognito issuer."""

    def resolve(self, subject: str, issuer: str) -> TenantMembership | None: ...
