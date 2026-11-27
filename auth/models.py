"""Typed authentication and permission contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from rag.agentic import VerifiedPrincipal


class Role(StrEnum):
    USER = "User"
    ADMIN = "Admin"


class Permission(StrEnum):
    DOCUMENT_UPLOAD = "document_upload"
    PRIVATE_RAG = "private_rag"
    RESEARCH_HISTORY = "research_history"
    INGESTION_CONTROL = "ingestion_control"
    MONITORING = "monitoring"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    REVOKED = "revoked"


ROLE_PERMISSIONS = {
    Role.USER: frozenset({Permission.DOCUMENT_UPLOAD, Permission.PRIVATE_RAG, Permission.RESEARCH_HISTORY}),
    Role.ADMIN: frozenset(
        {
            Permission.DOCUMENT_UPLOAD,
            Permission.PRIVATE_RAG,
            Permission.RESEARCH_HISTORY,
            Permission.INGESTION_CONTROL,
            Permission.MONITORING,
        }
    ),
}


@dataclass(frozen=True, slots=True)
class VerifiedIdentity:
    subject: str
    issuer: str
    client_id: str
    roles: frozenset[Role]


@dataclass(frozen=True, slots=True)
class TenantMembership:
    """Trusted server-side mapping; never deserialize from a request or token."""

    tenant_id: str
    owner_id: str
    subject: str = ""
    issuer: str = ""
    status: MembershipStatus = MembershipStatus.ACTIVE
    tenant_scopes: frozenset[str] = frozenset()
    administrative_permissions: frozenset[Permission] = frozenset()
    role: Role | None = None


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    identity: VerifiedIdentity
    principal: VerifiedPrincipal
    membership: TenantMembership

    def permits(self, permission: Permission) -> bool:
        if not any(permission in ROLE_PERMISSIONS[role] for role in self.identity.roles):
            return False
        if permission in {Permission.INGESTION_CONTROL, Permission.MONITORING}:
            return permission in self.membership.administrative_permissions
        return True
