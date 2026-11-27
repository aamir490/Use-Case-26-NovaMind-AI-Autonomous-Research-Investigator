"""Focused durable-work contracts; all DynamoDB behavior is mocked."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest

from ingestion.dynamodb_lifecycle import _record as parse_lifecycle_record
from ingestion.immutable_source import ImmutableSourceEvidence
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.upload_repository import UploadRepository
from ingestion.work import IngestionWork, stable_operation_identifiers
from ingestion.work_repository import (
    IngestionWorkConflict,
    IngestionWorkRepository,
    IngestionWorkRepositoryError,
)
from rag.models import TrustedAccessContext

NOW = "2026-11-25T00:00:00Z"
LATER = "2026-11-25T00:05:00Z"
TENANT = "tenant-a"
OWNER = "owner-a"
DOCUMENT_ID = "00dc745b-8676-53ae-80e1-647e990bdb65"
CHECKSUM = "a" * 64
OPERATION_ID, _ = stable_operation_identifiers(
    document_id=DOCUMENT_ID,
    staging_version="version-1",
    content_sha256=CHECKSUM,
)


def _context(owner: str = OWNER) -> TrustedAccessContext:
    return TrustedAccessContext(tenant_id=TENANT, principal_id=owner, owner_id=owner)


def _record(
    state: DocumentLifecycleState = DocumentLifecycleState.UPLOAD_ACCEPTED,
    version: int = 2,
    **overrides: Any,
) -> DocumentLifecycleRecord:
    values = {
        "document_id": DOCUMENT_ID,
        "tenant_id": TENANT,
        "owner_id": OWNER,
        "state": state,
        "version": version,
        "staging_key": f"novamind-staging/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/test.txt",
        "staging_version": "version-1",
        "content_sha256": CHECKSUM,
        "filename": "test.txt",
        "content_type": "text/plain",
        "size_bytes": 13,
        "uploaded_at": NOW,
    }
    values.update(overrides)
    return DocumentLifecycleRecord(**values)


def _item(record: DocumentLifecycleRecord, *, queued: bool = False) -> dict[str, dict[str, Any]]:
    item: dict[str, dict[str, Any]] = {
        "document_id": {"S": record.document_id},
        "tenant_id": {"S": record.tenant_id},
        "owner_id": {"S": record.owner_id},
        "state": {"S": record.state.value},
        "version": {"N": str(record.version)},
        "source_deleted": {"BOOL": False},
        "metadata_deleted": {"BOOL": False},
        "vectors_synchronized": {"BOOL": False},
        "retrieval_absence_confirmed": {"BOOL": False},
    }
    for name in (
        "staging_key",
        "staging_version",
        "content_sha256",
        "filename",
        "content_type",
        "uploaded_at",
        "immutable_source_key",
        "immutable_source_version",
        "immutable_source_sha256",
        "immutable_metadata_key",
        "immutable_metadata_version",
        "immutable_metadata_sha256",
        "ingestion_operation_id",
        "ingestion_client_token",
        "ingestion_lease_owner",
        "ingestion_lease_expires_at",
        "ingestion_next_attempt_at",
        "ingestion_submission_started_at",
        "ingestion_indexing_deadline_at",
    ):
        value = getattr(record, name)
        if value is not None:
            item[name] = {"S": value}
    if record.ingestion_attempt_count or queued:
        item["ingestion_attempt_count"] = {"N": str(record.ingestion_attempt_count)}
    if record.size_bytes is not None:
        item["size_bytes"] = {"N": str(record.size_bytes)}
    if queued:
        item["ingestion_work_pk"] = {"S": "D3-INDEX"}
        item["ingestion_work_sk"] = {"S": f"{record.ingestion_next_attempt_at or NOW}#{record.document_id}"}
    return item


def _queued(record: DocumentLifecycleRecord) -> DocumentLifecycleRecord:
    work = IngestionWork.from_lifecycle(record, next_attempt_at=NOW)
    return replace(
        record,
        ingestion_operation_id=work.operation_id,
        ingestion_client_token=work.client_token,
        ingestion_next_attempt_at=NOW,
    )


def _repository(client: MagicMock) -> IngestionWorkRepository:
    return IngestionWorkRepository(client=client, table_name="documents")


def _assert_exact_expression_bindings(request: dict[str, Any]) -> None:
    expressions = (
        request.get("KeyConditionExpression", ""),
        request.get("ConditionExpression", ""),
        request.get("UpdateExpression", ""),
    )
    values = set(request.get("ExpressionAttributeValues", {}))
    names = set(request.get("ExpressionAttributeNames", {}))
    referenced_values = set().union(
        *(set(re.findall(r"(?<!:):[A-Za-z0-9_]+", value)) for value in expressions)
    )
    referenced_names = set().union(*(set(re.findall(r"#[A-Za-z0-9_]+", value)) for value in expressions))

    assert values == referenced_values
    assert names == referenced_names


def test_upload_confirmation_registers_work_atomically_only_when_explicitly_enabled() -> None:
    client = MagicMock()
    context = _context()
    created = DocumentLifecycleRecord(
        document_id=DOCUMENT_ID,
        tenant_id=TENANT,
        owner_id=OWNER,
        state=DocumentLifecycleState.CREATED,
        version=1,
        filename="test.txt",
        content_type="text/plain",
        size_bytes=13,
    )
    checksum = "b" * 64
    key = f"novamind-staging/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/test.txt"

    accepted = UploadRepository(
        client=client,
        table_name="documents",
        durable_ingestion_work_enabled=True,
    ).confirm_upload(
        record=created,
        context=context,
        staging_key=key,
        staging_version="version-1",
        content_sha256=checksum,
    )

    request = client.update_item.call_args.kwargs
    assert accepted.state is DocumentLifecycleState.UPLOAD_ACCEPTED
    assert accepted.staging_version == "version-1"
    assert accepted.ingestion_operation_id is not None
    assert accepted.ingestion_client_token is not None
    assert "ingestion_work_pk" in request["UpdateExpression"]
    assert "ingestion_client_token" in request["UpdateExpression"]

    client.reset_mock()
    UploadRepository(client=client, table_name="documents").confirm_upload(
        record=created,
        context=context,
        staging_key=key,
        staging_version="version-1",
        content_sha256=checksum,
    )
    assert "ingestion_work_pk" not in client.update_item.call_args.kwargs["UpdateExpression"]


def test_registers_existing_upload_with_atomic_sparse_work_attributes() -> None:
    client = MagicMock()
    accepted = _record()
    queued = _queued(accepted)
    client.get_item.return_value = {"Item": _item(accepted)}
    client.update_item.return_value = {"Attributes": _item(queued, queued=True)}

    work = _repository(client).register_existing_upload(
        document_id=DOCUMENT_ID,
        access_context=_context(),
        expected_version=2,
        now=NOW,
    )

    request = client.update_item.call_args.kwargs
    assert work.operation_id == queued.ingestion_operation_id
    assert work.client_token == queued.ingestion_client_token
    assert "ingestion_work_pk" in request["UpdateExpression"]
    assert "attribute_not_exists(ingestion_operation_id)" in request["ConditionExpression"]
    assert "staging_version" in request["ConditionExpression"]
    assert "content_sha256" in request["ConditionExpression"]
    _assert_exact_expression_bindings(request)


def test_registration_is_stable_and_does_not_overwrite_existing_work() -> None:
    client = MagicMock()
    queued = _queued(_record())
    client.get_item.return_value = {"Item": _item(queued, queued=True)}

    work = _repository(client).register_existing_upload(
        document_id=DOCUMENT_ID,
        access_context=_context(),
        expected_version=2,
        now=LATER,
    )

    assert work.operation_id == queued.ingestion_operation_id
    assert work.client_token == queued.ingestion_client_token
    client.update_item.assert_not_called()


def test_cross_owner_and_stale_version_are_rejected_before_work_registration() -> None:
    client = MagicMock()
    client.get_item.return_value = {"Item": _item(_record())}
    repository = _repository(client)

    with pytest.raises(IngestionWorkConflict):
        repository.register_existing_upload(
            document_id=DOCUMENT_ID,
            access_context=_context("other-owner"),
            expected_version=2,
            now=NOW,
        )
    with pytest.raises(IngestionWorkConflict):
        repository.register_existing_upload(
            document_id=DOCUMENT_ID,
            access_context=_context(),
            expected_version=3,
            now=NOW,
        )
    client.update_item.assert_not_called()


def test_concurrent_claims_allow_only_one_worker() -> None:
    client = MagicMock()
    pending = replace(_queued(_record()), state=DocumentLifecycleState.INGESTION_PENDING, version=3)
    claimed = replace(
        pending,
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at="2026-11-25T00:01:00Z",
        ingestion_next_attempt_at="2026-11-25T00:01:00Z",
    )
    client.update_item.side_effect = [
        {"Attributes": _item(claimed, queued=True)},
        RuntimeError("ConditionalCheckFailedException"),
    ]
    work = IngestionWork.from_lifecycle(pending, next_attempt_at=NOW)
    repository = _repository(client)

    first = repository.claim(work=work, worker_id="worker-a", now=NOW, lease_seconds=60, max_attempts=3)
    with pytest.raises(IngestionWorkConflict):
        repository.claim(work=work, worker_id="worker-b", now=NOW, lease_seconds=60, max_attempts=3)

    assert first.lease_owner == "worker-a"
    assert (
        "attribute_not_exists(ingestion_lease_owner)"
        in client.update_item.call_args_list[0].kwargs["ConditionExpression"]
    )
    _assert_exact_expression_bindings(client.update_item.call_args_list[0].kwargs)


def test_expired_lease_returns_work_to_pending_without_changing_idempotency() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at="2026-11-24T23:59:00Z",
        ingestion_next_attempt_at="2026-11-24T23:59:00Z",
    )
    recovered = replace(
        indexing,
        state=DocumentLifecycleState.INGESTION_PENDING,
        version=5,
        ingestion_lease_owner=None,
        ingestion_lease_expires_at=None,
        ingestion_next_attempt_at=NOW,
    )
    client.update_item.return_value = {"Attributes": _item(recovered, queued=True)}

    result = _repository(client).recover_expired_lease(
        work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
        now=NOW,
        max_attempts=3,
    )

    assert result.client_token == indexing.ingestion_client_token
    assert result.operation_id == indexing.ingestion_operation_id
    assert "ingestion_lease_expires_at <= :now" in client.update_item.call_args.kwargs["ConditionExpression"]
    _assert_exact_expression_bindings(client.update_item.call_args.kwargs)


def test_final_expired_lease_fails_instead_of_returning_permanently_pending_work() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=3,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at="2026-11-24T23:59:00Z",
        ingestion_next_attempt_at="2026-11-24T23:59:00Z",
    )
    failed = replace(
        indexing,
        state=DocumentLifecycleState.INGESTION_FAILED,
        version=5,
        ingestion_lease_owner=None,
        ingestion_lease_expires_at=None,
        ingestion_next_attempt_at=None,
    )
    client.update_item.return_value = {"Attributes": _item(failed)}

    terminal = _repository(client).fail_expired_lease(
        work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
        now=NOW,
        max_attempts=3,
    )

    assert terminal.state is DocumentLifecycleState.INGESTION_FAILED
    request = client.update_item.call_args.kwargs
    assert "ingestion_lease_expires_at <= :now" in request["ConditionExpression"]
    _assert_exact_expression_bindings(request)


def test_retry_exhaustion_fails_terminally_and_removes_sparse_index() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=3,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
    )
    failed = replace(
        indexing,
        state=DocumentLifecycleState.INGESTION_FAILED,
        version=5,
        ingestion_lease_owner=None,
        ingestion_lease_expires_at=None,
        ingestion_next_attempt_at=None,
    )
    client.update_item.return_value = {"Attributes": _item(failed)}
    repository = _repository(client)
    work = IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW)

    with pytest.raises(IngestionWorkConflict):
        repository.schedule_retry(
            work=work,
            worker_id="worker-a",
            next_attempt_at=LATER,
            max_attempts=3,
            now=NOW,
        )
    terminal = repository.fail_terminal(work=work, worker_id="worker-a", now=NOW)

    assert terminal.state is DocumentLifecycleState.INGESTION_FAILED
    assert (
        "REMOVE ingestion_work_pk, ingestion_work_sk"
        in client.update_item.call_args.kwargs["UpdateExpression"]
    )
    _assert_exact_expression_bindings(client.update_item.call_args.kwargs)


def test_authorization_requires_verified_indexed_status_and_correct_lease() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
    )
    work = IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW)
    repository = _repository(client)

    with pytest.raises(ValueError):
        repository.authorize_indexed(
            work=work, worker_id="worker-a", verified_status="PARTIALLY_INDEXED", now=NOW
        )
    with pytest.raises(IngestionWorkConflict):
        repository.authorize_indexed(work=work, worker_id="worker-b", verified_status="INDEXED", now=NOW)
    client.update_item.assert_not_called()


def test_immutable_source_evidence_is_persisted_only_by_the_current_lease() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
    )
    evidence = ImmutableSourceEvidence(
        source_uri="s3://documents/source.txt",
        source_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt"
        ),
        source_version="source-v1",
        source_sha256=CHECKSUM,
        metadata_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt.metadata.json"
        ),
        metadata_version="metadata-v1",
        metadata_sha256="d" * 64,
    )
    stored = replace(
        indexing,
        immutable_source_key=evidence.source_key,
        immutable_source_version=evidence.source_version,
        immutable_source_sha256=evidence.source_sha256,
        immutable_metadata_key=evidence.metadata_key,
        immutable_metadata_version=evidence.metadata_version,
        immutable_metadata_sha256=evidence.metadata_sha256,
    )
    client.update_item.return_value = {"Attributes": _item(stored, queued=True)}

    result = _repository(client).record_immutable_source(
        work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
        worker_id="worker-a",
        evidence=evidence,
        now=NOW,
    )

    request = client.update_item.call_args.kwargs
    assert result.immutable_metadata_version == "metadata-v1"
    assert "immutable_source_sha256" in request["UpdateExpression"]
    assert "immutable_metadata_sha256" in request["UpdateExpression"]
    assert "ingestion_lease_owner = :lease_owner" in request["ConditionExpression"]
    assert "ingestion_lease_expires_at > :now" in request["ConditionExpression"]
    assert "attribute_not_exists(immutable_source_key)" in request["ConditionExpression"]
    _assert_exact_expression_bindings(request)


def test_expired_lease_cannot_persist_immutable_source_evidence() -> None:
    client = MagicMock()
    expired = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at="2026-11-24T23:59:59Z",
        ingestion_next_attempt_at="2026-11-24T23:59:59Z",
    )
    evidence = ImmutableSourceEvidence(
        source_uri="s3://documents/ignored",
        source_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt"
        ),
        source_version="source-v1",
        source_sha256=CHECKSUM,
        metadata_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt.metadata.json"
        ),
        metadata_version="metadata-v1",
        metadata_sha256="d" * 64,
    )

    with pytest.raises(IngestionWorkConflict):
        _repository(client).record_immutable_source(
            work=IngestionWork.from_lifecycle(expired, next_attempt_at=NOW),
            worker_id="worker-a",
            evidence=evidence,
            now=NOW,
        )
    client.update_item.assert_not_called()


def test_submission_deadline_transition_binds_only_referenced_expression_values() -> None:
    client = MagicMock()
    evidence = ImmutableSourceEvidence(
        source_uri="s3://documents/ignored",
        source_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt"
        ),
        source_version="source-v1",
        source_sha256=CHECKSUM,
        metadata_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt.metadata.json"
        ),
        metadata_version="metadata-v1",
        metadata_sha256="d" * 64,
    )
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
        immutable_source_key=evidence.source_key,
        immutable_source_version=evidence.source_version,
        immutable_source_sha256=evidence.source_sha256,
        immutable_metadata_key=evidence.metadata_key,
        immutable_metadata_version=evidence.metadata_version,
        immutable_metadata_sha256=evidence.metadata_sha256,
    )
    stored = replace(
        indexing,
        ingestion_submission_started_at=NOW,
        ingestion_indexing_deadline_at="2026-11-25T00:15:00Z",
    )
    client.update_item.return_value = {"Attributes": _item(stored, queued=True)}

    result = _repository(client).record_submission_started(
        work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
        worker_id="worker-a",
        indexing_deadline_at="2026-11-25T00:15:00Z",
        now=NOW,
    )

    assert result.indexing_deadline_at == "2026-11-25T00:15:00Z"
    _assert_exact_expression_bindings(client.update_item.call_args.kwargs)


def test_nonconditional_persistence_error_is_not_misreported_as_a_conflict() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
    )
    evidence = ImmutableSourceEvidence(
        source_uri="s3://documents/ignored",
        source_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt"
        ),
        source_version="source-v1",
        source_sha256=CHECKSUM,
        metadata_key=(
            f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
            f"immutable/{OPERATION_ID}/{CHECKSUM}/test.txt.metadata.json"
        ),
        metadata_version="metadata-v1",
        metadata_sha256="d" * 64,
    )
    client.update_item.side_effect = RuntimeError("service unavailable")

    with pytest.raises(IngestionWorkRepositoryError) as raised:
        _repository(client).record_immutable_source(
            work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
            worker_id="worker-a",
            evidence=evidence,
            now=NOW,
        )

    assert not isinstance(raised.value, IngestionWorkConflict)


def test_authorization_requires_canonical_immutable_source_evidence() -> None:
    client = MagicMock()
    indexing = replace(
        _queued(_record()),
        state=DocumentLifecycleState.INDEXING,
        version=4,
        ingestion_attempt_count=1,
        ingestion_lease_owner="worker-a",
        ingestion_lease_expires_at=LATER,
        ingestion_next_attempt_at=LATER,
    )

    with pytest.raises(IngestionWorkConflict):
        _repository(client).authorize_indexed(
            work=IngestionWork.from_lifecycle(indexing, next_attempt_at=NOW),
            worker_id="worker-a",
            verified_status="INDEXED",
            now=NOW,
        )
    client.update_item.assert_not_called()


def test_legacy_authorized_records_remain_readable_without_d3_work_attributes() -> None:
    legacy = _item(
        DocumentLifecycleRecord(
            document_id=DOCUMENT_ID,
            tenant_id=TENANT,
            owner_id=OWNER,
            state=DocumentLifecycleState.AUTHORIZED,
            version=5,
        )
    )

    record = parse_lifecycle_record(legacy)

    assert record is not None
    assert record.state is DocumentLifecycleState.AUTHORIZED
    assert record.staging_key is None
    assert record.ingestion_operation_id is None
