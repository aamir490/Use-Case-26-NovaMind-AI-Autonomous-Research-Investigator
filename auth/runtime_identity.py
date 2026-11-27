"""Fresh server-side membership reconstruction for trusted runtime boundaries."""

from __future__ import annotations

from auth.dynamodb_membership import DynamoMembershipRecord
from auth.models import (
    AuthenticatedUser,
    MembershipStatus,
    Permission,
    Role,
    TenantMembership,
    VerifiedIdentity,
)
from config import Settings
from rag.agentic import VerifiedPrincipal
from rag.models import TrustedAccessContext


def authenticated_user_from_membership_record(
    record: DynamoMembershipRecord,
    settings: Settings,
) -> AuthenticatedUser:
    """Construct a user only from a validated, current membership record."""

    if (
        record.issuer != settings.cognito_issuer
        or not record.subject
        or record.status != "ACTIVE"
        or record.tenant_id not in record.tenant_scopes
    ):
        raise ValueError("Membership issuer or subject is invalid.")
    try:
        role = Role(record.role)
        permissions = frozenset(Permission(value) for value in record.administrative_permissions)
        context = TrustedAccessContext(
            tenant_id=record.tenant_id,
            principal_id=record.subject,
            owner_id=record.owner_id,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Membership authorization data is invalid.") from exc

    return AuthenticatedUser(
        identity=VerifiedIdentity(
            subject=record.subject,
            issuer=record.issuer,
            client_id=settings.cognito_app_client_id,
            roles=frozenset({role}),
        ),
        principal=VerifiedPrincipal(
            access_context=context,
            authenticated=True,
            issuer=record.issuer,
        ),
        membership=TenantMembership(
            tenant_id=record.tenant_id,
            owner_id=record.owner_id,
            subject=record.subject,
            issuer=record.issuer,
            status=MembershipStatus.ACTIVE,
            tenant_scopes=record.tenant_scopes,
            administrative_permissions=permissions,
            role=role,
        ),
    )
