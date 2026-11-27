"""Fail-closed authorization reconciliation contracts.

The current access-token service preserves its established group-derived role
behavior. This explicit reconciliation helper is for the future composition
root that combines a verified Cognito group with a persistent membership role.
It is intentionally not wired into live routes in this offline foundation.
"""

from __future__ import annotations

from collections.abc import Iterable

from auth.models import Role


class RoleReconciliationError(ValueError):
    """Trusted role sources are absent, malformed, or inconsistent."""


def reconcile_roles(
    token_roles: Iterable[Role],
    membership_role: Role | str | None,
) -> frozenset[Role]:
    """Require the verified token and persistent membership to agree exactly.

    A role from either source alone cannot elevate privileges. Ambiguous
    multi-role tokens, missing membership, unknown values, and disagreement are
    rejected rather than downgraded or merged.
    """

    try:
        normalized_token_roles = frozenset(token_roles)
    except (TypeError, ValueError) as exc:
        raise RoleReconciliationError("Role sources are invalid.") from exc
    if not normalized_token_roles or any(not isinstance(role, Role) for role in normalized_token_roles):
        raise RoleReconciliationError("Role sources are invalid.")
    if membership_role is None:
        raise RoleReconciliationError("Membership role is required.")
    try:
        normalized_membership_role = (
            membership_role if isinstance(membership_role, Role) else Role(membership_role)
        )
    except (TypeError, ValueError) as exc:
        raise RoleReconciliationError("Membership role is invalid.") from exc
    if normalized_token_roles != frozenset({normalized_membership_role}):
        raise RoleReconciliationError("Role sources disagree.")
    return normalized_token_roles
