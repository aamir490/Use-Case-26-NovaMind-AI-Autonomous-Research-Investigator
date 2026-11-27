from uuid import UUID

import pytest

from ingestion.upload_identity import (
    TrustedAccessContext,
    derive_document_id,
    validate_upload_request_id,
)

REQUEST_ID = "550e8400-e29b-41d4-a716-446655440000"
OTHER_REQUEST_ID = "550e8400-e29b-41d4-a716-446655440001"


def context(
    tenant: str = "tenant-a",
    owner: str = "owner-a",
    principal: str = "principal-a",
) -> TrustedAccessContext:
    return TrustedAccessContext(
        principal_id=principal,
        tenant_id=tenant,
        owner_id=owner,
    )


def test_valid_request_id():
    assert validate_upload_request_id(REQUEST_ID) == REQUEST_ID


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        123,
        "invalid-uuid",
        REQUEST_ID.upper(),
        " " + REQUEST_ID,
        REQUEST_ID + " ",
        REQUEST_ID.replace("-", ""),
        "00000000-0000-0000-0000-000000000000",
        "550e8400-e29b-51d4-a716-446655440000",
        "550e8400-e29b-41d4-1716-446655440000",
    ],
)
def test_invalid_request_ids_are_rejected(value):
    with pytest.raises(ValueError):
        validate_upload_request_id(value)


def test_document_identifier_is_canonical_uuid5():
    result = derive_document_id(
        context=context(),
        request_id=REQUEST_ID,
    )

    assert str(UUID(result)) == result
    assert UUID(result).version == 5


def test_same_request_produces_same_document_identifier():
    first = derive_document_id(
        context=context(),
        request_id=REQUEST_ID,
    )

    second = derive_document_id(
        context=context(),
        request_id=REQUEST_ID,
    )

    assert first == second


def test_different_request_produces_different_document_identifier():
    first = derive_document_id(
        context=context(),
        request_id=REQUEST_ID,
    )

    second = derive_document_id(
        context=context(),
        request_id=OTHER_REQUEST_ID,
    )

    assert first != second


def test_cross_tenant_identifiers_are_isolated():
    first = derive_document_id(
        context=context(tenant="tenant-a"),
        request_id=REQUEST_ID,
    )

    second = derive_document_id(
        context=context(tenant="tenant-b"),
        request_id=REQUEST_ID,
    )

    assert first != second


def test_cross_owner_identifiers_are_isolated():
    first = derive_document_id(
        context=context(owner="owner-a"),
        request_id=REQUEST_ID,
    )

    second = derive_document_id(
        context=context(owner="owner-b"),
        request_id=REQUEST_ID,
    )

    assert first != second


def test_invalid_context_is_rejected():
    with pytest.raises(ValueError):
        derive_document_id(
            context=None,
            request_id=REQUEST_ID,
        )


def test_invalid_request_cannot_generate_document_identifier():
    with pytest.raises(ValueError):
        derive_document_id(
            context=context(),
            request_id="invalid-request",
        )
