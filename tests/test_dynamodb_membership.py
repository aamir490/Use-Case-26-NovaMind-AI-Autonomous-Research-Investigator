"""Offline tests for the read-only DynamoDB membership adapter."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from auth.dynamodb_membership import DynamoDbMembershipRepository, MembershipRepositoryError

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"
SUBJECT = "cognito-subject-a"
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeDynamoClient:
    def __init__(self, responses: list[Mapping[str, Any] | Exception]) -> None:
        self._responses = iter(responses)
        self.calls: list[dict[str, Any]] = []

    def get_item(self, **kwargs: Any) -> Mapping[str, Any]:
        self.calls.append(kwargs)
        response = next(self._responses)
        if isinstance(response, Exception):
            raise response
        return response


def _item(**overrides: Any) -> dict[str, Any]:
    values = {
        "pk": {"S": f"ISSUER#{ISSUER}"},
        "sk": {"S": f"SUBJECT#{SUBJECT}"},
        "issuer": {"S": ISSUER},
        "subject": {"S": SUBJECT},
        "tenant_id": {"S": "tenant-a"},
        "owner_id": {"S": "owner-a"},
        "role": {"S": "User"},
        "status": {"S": "ACTIVE"},
        "version": {"N": "1"},
        "updated_at": {"S": "2026-11-23T00:00:00Z"},
        "tenant_scopes": {"SS": ["tenant-a"]},
        "administrative_permissions": {"SS": ["private:research"]},
    }
    values.update(overrides)
    return values


def _repository(client: FakeDynamoClient) -> DynamoDbMembershipRepository:
    return DynamoDbMembershipRepository(
        client=client,
        table_name="novamind-aiagent-memberships-dev",
        record_factory=lambda record: record,
    )


def test_authorized_membership_uses_strong_exact_lookup() -> None:
    client = FakeDynamoClient([{"Item": _item()}])

    membership = _repository(client).get_membership(subject=SUBJECT, issuer=ISSUER)

    assert membership is not None
    assert membership.tenant_id == "tenant-a"
    assert membership.role == "User"
    assert client.calls == [
        {
            "TableName": "novamind-aiagent-memberships-dev",
            "Key": {"pk": {"S": f"ISSUER#{ISSUER}"}, "sk": {"S": f"SUBJECT#{SUBJECT}"}},
            "ConsistentRead": True,
        }
    ]


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"Item": _item(status={"S": "REVOKED"})},
        {"Item": _item(status={"S": "DISABLED"})},
        {"Item": _item(subject={"S": "other-subject"})},
        {"Item": _item(issuer={"S": "https://wrong.example"})},
        {"Item": _item(pk={"S": "ISSUER#https://wrong.example"})},
        {"Item": _item(sk={"S": "SUBJECT#other-subject"})},
        {"Item": _item(role={"S": "SuperAdmin"})},
        {"Item": _item(tenant_scopes={"SS": ["tenant-b"]})},
        {"Item": _item(tenant_scopes={"S": "tenant-a"})},
        {"Item": _item(administrative_permissions={"S": "admin"})},
        {"Item": _item(version={"N": "not-a-number"})},
    ],
)
def test_untrusted_or_inactive_records_fail_closed(response: Mapping[str, Any]) -> None:
    repository = _repository(FakeDynamoClient([response]))

    assert repository.get_membership(subject=SUBJECT, issuer=ISSUER) is None


def test_dynamodb_failure_is_sanitized_and_chained() -> None:
    repository = _repository(FakeDynamoClient([RuntimeError("network detail")]))

    with pytest.raises(MembershipRepositoryError) as error:
        repository.get_membership(subject=SUBJECT, issuer=ISSUER)

    assert str(error.value) == "Membership lookup is unavailable."
    assert isinstance(error.value.__cause__, RuntimeError)


def test_invalid_dynamodb_response_shape_is_sanitized() -> None:
    repository = _repository(FakeDynamoClient([[]]))

    with pytest.raises(MembershipRepositoryError, match="invalid data"):
        repository.get_membership(subject=SUBJECT, issuer=ISSUER)


def test_membership_changes_are_observed_between_requests() -> None:
    client = FakeDynamoClient(
        [
            {"Item": _item(status={"S": "ACTIVE"}, version={"N": "1"})},
            {"Item": _item(status={"S": "REVOKED"}, version={"N": "2"})},
        ]
    )
    repository = _repository(client)

    assert repository.get_membership(subject=SUBJECT, issuer=ISSUER) is not None
    assert repository.get_membership(subject=SUBJECT, issuer=ISSUER) is None


def test_lookup_does_not_accept_client_selected_tenant_or_role() -> None:
    repository = _repository(FakeDynamoClient([{"Item": _item(role={"S": "User"})}]))

    membership = repository.get_membership(subject=SUBJECT, issuer=ISSUER)

    assert membership is not None
    assert membership.tenant_id == "tenant-a"
    assert membership.role == "User"


def test_legacy_tenant_scope_alias_must_exactly_match_canonical_scope() -> None:
    client = FakeDynamoClient(
        [
            {"Item": _item(authorized_tenant_ids={"SS": ["tenant-a"]})},
            {"Item": _item(authorized_tenant_ids={"SS": ["tenant-b"]})},
        ]
    )
    repository = _repository(client)

    assert repository.get_membership(subject=SUBJECT, issuer=ISSUER) is not None
    assert repository.get_membership(subject=SUBJECT, issuer=ISSUER) is None


def test_adapter_key_contract_matches_phase4b2_membership_design() -> None:
    template = (
        PROJECT_ROOT / "infra" / "cloudformation" / "templates" / "phase4b2-memberships-nondeployable.yaml"
    ).read_text(encoding="utf-8")
    adapter = (PROJECT_ROOT / "auth" / "dynamodb_membership.py").read_text(encoding="utf-8")

    assert "AttributeName: pk" in template
    assert "AttributeName: sk" in template
    assert '"pk": {"S": f"ISSUER#{issuer}"}' in adapter
    assert '"sk": {"S": f"SUBJECT#{subject}"}' in adapter


def test_adapter_has_no_dynamodb_writes_or_network_client_creation() -> None:
    adapter = (PROJECT_ROOT / "auth" / "dynamodb_membership.py").read_text(encoding="utf-8")

    for forbidden in ("boto3", "put_item", "update_item", "delete_item", "scan(", "query("):
        assert forbidden not in adapter
