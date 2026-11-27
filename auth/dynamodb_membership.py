"""Fail-closed DynamoDB membership lookup contract for future runtime wiring."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar


class MembershipRepositoryError(RuntimeError):
    """Sanitized persistent-membership lookup failure."""


class DynamoDbMembershipClient(Protocol):
    """Minimal injected boundary for DynamoDB's strongly consistent GetItem call."""

    def get_item(
        self,
        *,
        TableName: str,
        Key: Mapping[str, Mapping[str, str]],
        ConsistentRead: bool,
    ) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class DynamoMembershipRecord:
    """Validated, server-owned membership data read from the persistent store."""

    issuer: str
    subject: str
    tenant_id: str
    owner_id: str
    role: str
    status: str
    version: int
    updated_at: str
    tenant_scopes: frozenset[str]
    administrative_permissions: frozenset[str]

    @property
    def authorized_tenant_ids(self) -> frozenset[str]:
        """Compatibility view; ``tenant_scopes`` is the canonical persisted field."""

        return self.tenant_scopes


MembershipResult = TypeVar("MembershipResult")


class DynamoDbMembershipRepository:
    """Read-only exact issuer/subject membership repository.

    ``record_factory`` adapts a validated storage record to the application's existing
    trusted-membership domain model. This keeps DynamoDB storage concerns separate from
    JWT validation and avoids creating a second identity system.
    """

    def __init__(
        self,
        *,
        client: DynamoDbMembershipClient,
        table_name: str,
        record_factory: Callable[[DynamoMembershipRecord], MembershipResult],
    ) -> None:
        if not table_name.strip():
            raise ValueError("Membership table name is required.")
        self._client = client
        self._table_name = table_name
        self._record_factory = record_factory

    def get_membership(self, subject: str, issuer: str) -> MembershipResult | None:
        """Return only an active, exact, validated membership record.

        No caller-provided tenant, owner, role, or authorization state participates in
        this lookup. Missing, malformed, disabled, revoked, mismatched, and unsupported
        records return no membership. DynamoDB failures raise a sanitized exception.
        """

        if not issuer.strip() or not subject.strip():
            return None

        try:
            response = self._client.get_item(
                TableName=self._table_name,
                Key={"pk": {"S": f"ISSUER#{issuer}"}, "sk": {"S": f"SUBJECT#{subject}"}},
                ConsistentRead=True,
            )
        except Exception as exc:
            raise MembershipRepositoryError("Membership lookup is unavailable.") from exc

        if not isinstance(response, Mapping):
            raise MembershipRepositoryError("Membership lookup returned invalid data.")
        item = response.get("Item")
        if not isinstance(item, Mapping):
            return None

        record = _validated_record(item, issuer=issuer, subject=subject)
        if record is None:
            return None
        return self._record_factory(record)

    def resolve(self, subject: str, issuer: str) -> MembershipResult | None:
        """Implement the application's membership repository boundary."""

        return self.get_membership(subject, issuer)


def _validated_record(
    item: Mapping[str, Any],
    *,
    issuer: str,
    subject: str,
) -> DynamoMembershipRecord | None:
    tenant_id = _string_attribute(item, "tenant_id")
    owner_id = _string_attribute(item, "owner_id")
    role = _string_attribute(item, "role")
    status = _string_attribute(item, "status")
    updated_at = _string_attribute(item, "updated_at")
    version = _number_attribute(item, "version")
    tenant_scopes = _tenant_scopes(item)
    administrative_permissions = _optional_string_set_attribute(item, "administrative_permissions")

    if (
        _string_attribute(item, "pk") != f"ISSUER#{issuer}"
        or _string_attribute(item, "sk") != f"SUBJECT#{subject}"
        or ("issuer" in item and _string_attribute(item, "issuer") != issuer)
        or ("subject" in item and _string_attribute(item, "subject") != subject)
        or not tenant_id
        or not owner_id
        or role not in {"User", "Admin"}
        or status != "ACTIVE"
        or version is None
        or version < 1
        or not updated_at
        or tenant_scopes is None
        or tenant_id not in tenant_scopes
        or administrative_permissions is None
    ):
        return None

    return DynamoMembershipRecord(
        issuer=issuer,
        subject=subject,
        tenant_id=tenant_id,
        owner_id=owner_id,
        role=role,
        status=status,
        version=version,
        updated_at=updated_at,
        tenant_scopes=tenant_scopes,
        administrative_permissions=administrative_permissions,
    )


def _string_attribute(item: Mapping[str, Any], name: str) -> str | None:
    value = item.get(name)
    if not isinstance(value, Mapping):
        return None
    string_value = value.get("S")
    if not isinstance(string_value, str) or not string_value.strip():
        return None
    return string_value


def _number_attribute(item: Mapping[str, Any], name: str) -> int | None:
    value = item.get(name)
    if not isinstance(value, Mapping):
        return None
    number_value = value.get("N")
    if not isinstance(number_value, str) or not number_value.isdecimal():
        return None
    return int(number_value)


def _tenant_scopes(item: Mapping[str, Any]) -> frozenset[str] | None:
    """Accept the legacy alias only when it exactly agrees with canonical scopes."""

    canonical_scopes = _required_string_set_attribute(item, "tenant_scopes")
    if canonical_scopes is None:
        return None
    if "authorized_tenant_ids" not in item:
        return canonical_scopes

    legacy_scopes = _optional_string_set_attribute(item, "authorized_tenant_ids")
    if legacy_scopes is not None and legacy_scopes != canonical_scopes:
        return None
    return canonical_scopes if legacy_scopes is not None else None


def _required_string_set_attribute(item: Mapping[str, Any], name: str) -> frozenset[str] | None:
    if name not in item:
        return None
    return _optional_string_set_attribute(item, name)


def _optional_string_set_attribute(item: Mapping[str, Any], name: str) -> frozenset[str] | None:
    if name not in item:
        return frozenset()
    value = item.get(name)
    if not isinstance(value, Mapping):
        return None
    set_value = value.get("SS")
    if (
        not isinstance(set_value, list)
        or not set_value
        or any(not isinstance(entry, str) or not entry for entry in set_value)
    ):
        return None
    return frozenset(set_value)
