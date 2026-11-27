"""Security regression tests for owner-scoped document listing."""

from unittest.mock import Mock

import pytest

from ingestion.document_repository import DocumentRepository, tenant_owner_key
from rag.models import TrustedAccessContext

DOC_ID = "939a0fcb-4e85-4e18-a583-07d59c31d790"
NEXT_ID = "188e6efd-ed5c-4dfe-a658-54c0a240140a"

CONTEXT = TrustedAccessContext(
    tenant_id="tenant-a",
    owner_id="owner-a",
    principal_id="owner-a",
)


def make_record(**overrides):
    item = {
        "document_id": {"S": DOC_ID},
        "tenant_id": {"S": "tenant-a"},
        "owner_id": {"S": "owner-a"},
        "tenant_owner_key": {"S": tenant_owner_key(CONTEXT)},
        "state": {"S": "authorized"},
        "version": {"N": "5"},
        "filename": {"S": "research.txt"},
        "size_bytes": {"N": "402"},
        "content_type": {"S": "text/plain"},
        "uploaded_at": {"S": "2026-11-24T13:30:25Z"},
        "document_key": {"S": "private/internal/path"},
    }
    item.update(overrides)
    return item


@pytest.fixture
def repository():
    client = Mock()
    client.query.return_value = {
        "Items": [{"document_id": {"S": DOC_ID}}],
    }
    client.get_item.return_value = {"Item": make_record()}
    return DocumentRepository(client=client, table_name="documents"), client


def test_owner_can_list_document(repository):
    repo, client = repository
    result = repo.list_documents(context=CONTEXT)

    assert len(result["documents"]) == 1
    document = result["documents"][0]
    assert document["document_id"] == DOC_ID
    assert document["filename"] == "research.txt"
    assert document["size_bytes"] == 402
    assert document["state"] == "authorized"
    assert result["next_cursor"] is None

    query = client.query.call_args.kwargs
    assert query["IndexName"] == "TenantOwnerIndex"
    assert query["ExpressionAttributeValues"] == {
        ":owner": {"S": tenant_owner_key(CONTEXT)},
    }

    lookup = client.get_item.call_args.kwargs
    assert lookup["ConsistentRead"] is True
    client.scan.assert_not_called()


@pytest.mark.parametrize(
    "overrides",
    [
        {"tenant_id": {"S": "tenant-b"}},
        {"owner_id": {"S": "owner-b"}},
        {"tenant_owner_key": {"S": "incorrect-owner-key"}},
        {"document_id": {"S": NEXT_ID}},
        {"state": {"S": "revoked"}},
        {"state": {"S": "deletion_pending"}},
        {"state": {"S": "deleted"}},
        {"state": {"S": "invalid-state"}},
        {"version": {"N": "0"}},
    ],
)
def test_unauthorized_or_invalid_records_are_hidden(repository, overrides):
    repo, client = repository
    client.get_item.return_value = {"Item": make_record(**overrides)}
    assert repo.list_documents(context=CONTEXT)["documents"] == []


def test_missing_base_table_record_is_hidden(repository):
    repo, client = repository
    client.get_item.return_value = {}
    assert repo.list_documents(context=CONTEXT)["documents"] == []


def test_internal_metadata_is_not_exposed(repository):
    repo, _ = repository
    document = repo.list_documents(context=CONTEXT)["documents"][0]

    assert set(document) == {
        "document_id",
        "filename",
        "content_type",
        "size_bytes",
        "uploaded_at",
        "state",
    }


def test_empty_owner_library(repository):
    repo, client = repository
    client.query.return_value = {"Items": []}

    assert repo.list_documents(context=CONTEXT) == {
        "documents": [],
        "next_cursor": None,
    }
    client.get_item.assert_not_called()


@pytest.mark.parametrize("limit", [0, -1, 21, 100, True])
def test_invalid_page_sizes_rejected(repository, limit):
    repo, client = repository

    with pytest.raises(ValueError):
        repo.list_documents(context=CONTEXT, limit=limit)

    client.query.assert_not_called()


def test_invalid_cursor_rejected(repository):
    repo, client = repository

    with pytest.raises(ValueError):
        repo.list_documents(context=CONTEXT, cursor="invalid-cursor")

    client.query.assert_not_called()


def test_cursor_remains_bound_to_authenticated_owner(repository):
    repo, client = repository
    repo.list_documents(context=CONTEXT, cursor=NEXT_ID)

    assert client.query.call_args.kwargs["ExclusiveStartKey"] == {
        "document_id": {"S": NEXT_ID},
        "tenant_owner_key": {"S": tenant_owner_key(CONTEXT)},
    }


def test_valid_next_cursor(repository):
    repo, client = repository
    client.query.return_value["LastEvaluatedKey"] = {
        "document_id": {"S": DOC_ID},
        "tenant_owner_key": {"S": tenant_owner_key(CONTEXT)},
    }

    result = repo.list_documents(context=CONTEXT)
    assert result["next_cursor"] == DOC_ID


def test_foreign_owner_pagination_is_rejected(repository):
    repo, client = repository
    client.query.return_value["LastEvaluatedKey"] = {
        "document_id": {"S": DOC_ID},
        "tenant_owner_key": {"S": "foreign-owner"},
    }

    with pytest.raises(RuntimeError):
        repo.list_documents(context=CONTEXT)


def test_dynamodb_failure_does_not_return_partial_data(repository):
    repo, client = repository
    client.get_item.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(RuntimeError):
        repo.list_documents(context=CONTEXT)


def test_composite_owner_keys_do_not_collide():
    first = TrustedAccessContext(tenant_id="a-b", owner_id="c", principal_id="c")
    second = TrustedAccessContext(tenant_id="a", owner_id="b-c", principal_id="b-c")

    assert tenant_owner_key(first) != tenant_owner_key(second)
