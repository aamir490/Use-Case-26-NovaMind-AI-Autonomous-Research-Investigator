"""Offline D5 contracts: all AWS calls are mocked."""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from ingestion.deletion import (
    CleanupConflict,
    DeleteConflict,
    DeleteNotFound,
    DeletionWorker,
    can_request,
    plan_for,
    request_deletion,
)
from ingestion.dynamodb_lifecycle import _record
from ingestion.work import stable_operation_identifiers, utc_timestamp
from rag.models import TrustedAccessContext

DOC = "97f6e6cb-5bae-5d20-97e6-9bcea988a645"
TENANT = "test-tenant"
OWNER = "test-owner"
FILENAME = "test.txt"
SHA = "a" * 64
OP, TOKEN = stable_operation_identifiers(document_id=DOC, staging_version="stage-v1", content_sha256=SHA)
SUFFIX = f"tenants/{TENANT}/owners/{OWNER}/documents/{DOC}/"
STAGING = "novamind-staging/" + SUFFIX + FILENAME
SOURCE = "novamind-documents/" + SUFFIX + f"immutable/{OP}/{SHA}/{FILENAME}"
META = SOURCE + ".metadata.json"
CONTEXT = TrustedAccessContext(tenant_id=TENANT, owner_id=OWNER, principal_id=OWNER)


def s(value):
    return {"S": value}


def n(value):
    return {"N": str(value)}


def fixture_record():
    return {
        "document_id": s(DOC), "tenant_id": s(TENANT), "owner_id": s(OWNER),
        "tenant_owner_key": s('["test-tenant","test-owner"]'), "state": s("authorized"),
        "version": n(7), "filename": s(FILENAME), "content_type": s("text/plain"), "size_bytes": n(9),
        "staging_key": s(STAGING), "staging_version": s("stage-v1"), "content_sha256": s(SHA),
        "immutable_source_key": s(SOURCE), "immutable_source_version": s("source-v1"),
        "immutable_source_sha256": s(SHA), "immutable_metadata_key": s(META),
        "immutable_metadata_version": s("meta-v1"), "immutable_metadata_sha256": s("b" * 64),
        "ingestion_operation_id": s(OP), "ingestion_client_token": s(TOKEN),
    }


def pending(phase="staging"):
    item = fixture_record()
    now = utc_timestamp()
    item.update(state=s("deletion_pending"), version=n(9), deletion_requested_at=s(now), deletion_phase=s(phase),
                deletion_attempt_count=n(1), deletion_lease_owner=s("worker"),
                deletion_lease_expires_at=s(utc_timestamp(datetime.now(UTC) + timedelta(seconds=150))),
                ingestion_work_pk=s("D5-DELETE"), ingestion_work_sk=s(now + "#" + DOC))
    for flag, phases in (
        ("source_deleted", {"metadata", "vectors", "verify", "complete"}),
        ("metadata_deleted", {"vectors", "verify", "complete"}),
        ("vectors_synchronized", {"verify", "complete"}),
        ("retrieval_absence_confirmed", {"complete"}),
    ):
        if phase in phases:
            item[flag] = {"BOOL": True}
    return item


def test_request_atomic_revocation(monkeypatch):
    monkeypatch.setenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", "true")
    client = MagicMock()
    client.get_item.return_value = {"Item": fixture_record()}
    result = request_deletion(client, "table", context=CONTEXT, document_id=DOC)
    assert result == {"document_id": DOC, "state": "deletion_pending", "cleanup_blocked": False}
    assert client.get_item.call_args.kwargs["ConsistentRead"] is True
    args = client.update_item.call_args.kwargs
    assert args["ExpressionAttributeValues"][":pending"] == s("deletion_pending")
    assert args["ExpressionAttributeValues"][":next"] == n(9)
    assert args["ExpressionAttributeValues"][":queue"] == s("D5-DELETE")
    assert "attribute_not_exists(ingestion_work_pk)" in args["ConditionExpression"]
    assert "tenant_owner_key =" in args["ConditionExpression"]
    assert client.update_item.call_count == 1


@pytest.mark.parametrize("owner,tenant", [("other", TENANT), (OWNER, "other")])
def test_wrong_owner_or_tenant(monkeypatch, owner, tenant):
    monkeypatch.setenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", "true")
    client = MagicMock()
    client.get_item.return_value = {"Item": fixture_record()}
    with pytest.raises(DeleteNotFound):
        request_deletion(client, "table", context=TrustedAccessContext(tenant_id=tenant, owner_id=owner,
                         principal_id=owner), document_id=DOC)
    client.update_item.assert_not_called()


def test_disabled_never_reads(monkeypatch):
    monkeypatch.delenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", raising=False)
    client = MagicMock()
    with pytest.raises(DeleteConflict):
        request_deletion(client, "table", context=CONTEXT, document_id=DOC)
    client.get_item.assert_not_called()
    client.update_item.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("immutable_source_key", "wrong/key"), ("immutable_source_version", "null"),
    ("immutable_metadata_key", "wrong/metadata"), ("staging_key", "wrong/staging"),
    ("ingestion_client_token", "wrong-token"), ("filename", "../test.txt"),
])
def test_unsafe_evidence(monkeypatch, field, value):
    monkeypatch.setenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", "true")
    item = fixture_record()
    item[field] = s(value)
    assert not can_request(item, _record(item))
    client = MagicMock()
    client.get_item.return_value = {"Item": item}
    with pytest.raises(DeleteConflict):
        request_deletion(client, "table", context=CONTEXT, document_id=DOC)
    client.update_item.assert_not_called()


def test_legacy_and_active_ingestion_blocked(monkeypatch):
    monkeypatch.setenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", "true")
    item = fixture_record()
    item["ingestion_work_pk"] = s("D3-INDEX")
    assert not can_request(item, _record(item))
    item = fixture_record()
    for key in tuple(item):
        if key.startswith(("staging_", "immutable_", "ingestion_")) or key == "content_sha256":
            item.pop(key)
    assert not can_request(item, _record(item))


def test_repeat_request_does_not_write(monkeypatch):
    monkeypatch.setenv("NOVAMIND_DOCUMENT_DELETION_ENABLED", "true")
    client = MagicMock()
    client.get_item.return_value = {"Item": pending()}
    assert request_deletion(client, "table", context=CONTEXT, document_id=DOC)["state"] == "deletion_pending"
    client.update_item.assert_not_called()


def worker():
    return DeletionWorker(ddb=MagicMock(), s3=MagicMock(), bedrock=MagicMock(), retrieval=MagicMock(),
                          table="table", bucket="bucket", account="123456789012", kb="kb", data_source="ds")


def inventory(versions):
    return {"IsTruncated": False, "Versions": [{"Key": k, "VersionId": v} for k, v in versions.items()]}


def test_exact_version_only():
    w = worker()
    w.s3.list_object_versions.side_effect = [inventory({STAGING: "stage-v1"}), inventory({SOURCE: "source-v1", META: "meta-v1"}),
                                            inventory({}), inventory({SOURCE: "source-v1", META: "meta-v1"})]
    assert w._step(pending(), lambda: 100_000) == "source"
    assert w.s3.delete_object.call_args.kwargs == {"Bucket": "bucket", "Key": STAGING, "VersionId": "stage-v1",
                                                 "ExpectedBucketOwner": "123456789012"}


@pytest.mark.parametrize("unexpected", [inventory({STAGING: "other-version"}), inventory({STAGING + ".other": "v"}),
                                        {"IsTruncated": True}, {"IsTruncated": False, "DeleteMarkers": [{"Key": STAGING}]}])
def test_unknown_versions_never_deleted(unexpected):
    w = worker()
    w.s3.list_object_versions.return_value = unexpected
    with pytest.raises(CleanupConflict):
        w._step(pending(), lambda: 100_000)
    w.s3.delete_object.assert_not_called()
    w.bedrock.delete_knowledge_base_documents.assert_not_called()


def kb_status(state):
    return {"documentDetails": [{"knowledgeBaseId": "kb", "dataSourceId": "ds", "status": state,
                                 "identifier": {"dataSourceType": "S3", "s3": {"uri": "s3://bucket/" + SOURCE}}}]}


def test_vectors_require_absent_storage():
    w = worker()
    w.s3.list_object_versions.side_effect = [inventory({}), inventory({SOURCE: "source-v1"})]
    with pytest.raises(CleanupConflict):
        w._step(pending("vectors"), lambda: 100_000)
    w.bedrock.delete_knowledge_base_documents.assert_not_called()


def test_direct_delete_then_poll():
    w = worker()
    w.s3.list_object_versions.return_value = inventory({})
    w.bedrock.get_knowledge_base_documents.return_value = kb_status("INDEXED")
    assert w._step(pending("vectors"), lambda: 100_000) is None
    args = w.bedrock.delete_knowledge_base_documents.call_args.kwargs
    assert args["documentIdentifiers"] == [{"dataSourceType": "S3", "s3": {"uri": "s3://bucket/" + SOURCE}}]
    assert len(args["clientToken"]) == 64
    w.bedrock.get_knowledge_base_documents.return_value = kb_status("NOT_FOUND")
    assert w._step(pending("vectors"), lambda: 100_000) == "verify"
    assert w.bedrock.delete_knowledge_base_documents.call_count == 1


def test_retrieval_must_be_empty():
    w = worker()
    w.s3.list_object_versions.return_value = inventory({})
    w.bedrock.get_knowledge_base_documents.return_value = kb_status("NOT_FOUND")
    w.retrieval.retrieve.return_value = {"retrievalResults": [{"content": {"text": "still present"}}]}
    with pytest.raises(RuntimeError):
        w._step(pending("verify"), lambda: 100_000)
    w.retrieval.retrieve.return_value = {"retrievalResults": []}
    assert w._step(pending("verify"), lambda: 100_000) == "complete"
    assert w._step(pending("complete"), lambda: 100_000) == "deleted"


def test_cleanup_completion_requires_all_flags():
    w = worker()
    with pytest.raises(CleanupConflict):
        w._finish(pending("vectors"), now=datetime.now(UTC), complete=True)
    w.ddb.update_item.assert_not_called()
    w._finish(pending("complete"), now=datetime.now(UTC), complete=True)
    args = w.ddb.update_item.call_args.kwargs
    assert args["ExpressionAttributeValues"][":deleted"] == s("deleted")
    assert "ingestion_work_pk" in args["UpdateExpression"].split(" REMOVE ")[1]
    assert "deletion_lease_owner = :lease" in args["ConditionExpression"]


def test_wrong_provider_identity_never_confirms():
    w = worker()
    w.s3.list_object_versions.return_value = inventory({})
    wrong = deepcopy(kb_status("NOT_FOUND"))
    wrong["documentDetails"][0]["dataSourceId"] = "other"
    w.bedrock.get_knowledge_base_documents.return_value = wrong
    with pytest.raises(CleanupConflict):
        w._step(pending("vectors"), lambda: 100_000)
    w.bedrock.delete_knowledge_base_documents.assert_not_called()
