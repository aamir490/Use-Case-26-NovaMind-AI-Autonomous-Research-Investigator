"""Focused contracts for bounded durable document-indexing orchestration."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from config import Settings
from ingestion.direct_documents import (
    DirectDocumentResult,
    DirectDocumentStatus,
    VerifiedIndexingEvidence,
)
from ingestion.immutable_source import (
    ImmutableSourceEvidence,
    SourceIntegrityConflict,
    SourcePreparationUnavailable,
)
from ingestion.lifecycle import DocumentLifecycleState
from ingestion.work import IngestionWork
from ingestion.work_repository import IngestionWorkConflict
from ingestion.worker import DurableIngestionWorker

NOW = datetime(2026, 11, 25, tzinfo=UTC)
TENANT = "tenant-a"
OWNER = "owner-a"
DOCUMENT_ID = "00dc745b-8676-53ae-80e1-647e990bdb65"
CHECKSUM = "a" * 64


def _settings(**overrides: Any) -> Settings:
    values = {
        "durable_ingestion_worker_enabled": True,
        "ingestion_worker_batch_size": 5,
        "ingestion_worker_lease_seconds": 90,
        "ingestion_worker_max_attempts": 3,
        "ingestion_worker_retry_delay_seconds": 30,
        "ingestion_worker_indexing_deadline_seconds": 900,
    }
    values.update(overrides)
    return Settings(**values)


def _work(
    state: DocumentLifecycleState = DocumentLifecycleState.INGESTION_PENDING,
    **overrides: Any,
) -> IngestionWork:
    values = {
        "document_id": DOCUMENT_ID,
        "tenant_id": TENANT,
        "owner_id": OWNER,
        "lifecycle_state": state,
        "lifecycle_version": 3,
        "staging_key": (
            f"novamind-staging/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/report.txt"
        ),
        "staging_version": "staging-v1",
        "content_sha256": CHECKSUM,
        "filename": "report.txt",
        "content_type": "text/plain",
        "size_bytes": 10,
        "uploaded_at": "2026-11-25T00:00:00Z",
        "operation_id": "d3-index-operation-1",
        "client_token": "c" * 64,
        "attempt_count": 0,
        "next_attempt_at": "2026-11-25T00:00:00Z",
    }
    if state is DocumentLifecycleState.INDEXING:
        values.update(
            {
                "attempt_count": 1,
                "lease_owner": "worker-a",
                "lease_expires_at": "2026-11-25T00:05:00Z",
            }
        )
    values.update(overrides)
    return IngestionWork(**values)


def _evidence() -> ImmutableSourceEvidence:
    source_key = (
        f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
        f"immutable/d3-index-operation-1/{CHECKSUM}/report.txt"
    )
    return ImmutableSourceEvidence(
        source_uri=f"s3://documents/{source_key}",
        source_key=source_key,
        source_version="source-v1",
        source_sha256=CHECKSUM,
        metadata_key=f"{source_key}.metadata.json",
        metadata_version="metadata-v1",
        metadata_sha256="b" * 64,
    )


class _Repository:
    def __init__(self, due: tuple[IngestionWork, ...], *, claim_error: Exception | None = None) -> None:
        self.due = due
        self.claim_error = claim_error
        self.calls: list[str] = []

    def query_due_work(self, **_: Any) -> tuple[IngestionWork, ...]:
        self.calls.append("query")
        return self.due

    def promote_pending(self, *, work: IngestionWork, **_: Any) -> IngestionWork:
        self.calls.append("promote")
        return replace(work, lifecycle_state=DocumentLifecycleState.INGESTION_PENDING, lifecycle_version=4)

    def claim(self, *, work: IngestionWork, worker_id: str, **_: Any) -> IngestionWork:
        self.calls.append("claim")
        if self.claim_error is not None:
            raise self.claim_error
        return replace(
            work,
            lifecycle_state=DocumentLifecycleState.INDEXING,
            lifecycle_version=work.lifecycle_version + 1,
            attempt_count=1,
            lease_owner=worker_id,
            lease_expires_at="2026-11-25T00:05:00Z",
        )

    def recover_expired_lease(self, **_: Any) -> IngestionWork:
        self.calls.append("recover")
        return _work()

    def fail_expired_lease(self, **_: Any) -> object:
        self.calls.append("fail_expired")
        return object()

    def record_immutable_source(
        self,
        *,
        work: IngestionWork,
        evidence: ImmutableSourceEvidence,
        **_: Any,
    ) -> IngestionWork:
        self.calls.append("record_source")
        return replace(
            work,
            immutable_source_key=evidence.source_key,
            immutable_source_version=evidence.source_version,
            immutable_source_sha256=evidence.source_sha256,
            immutable_metadata_key=evidence.metadata_key,
            immutable_metadata_version=evidence.metadata_version,
            immutable_metadata_sha256=evidence.metadata_sha256,
        )

    def authorize_indexed(self, **_: Any) -> object:
        self.calls.append("authorize")
        return object()

    def record_submission_started(self, *, work: IngestionWork, **_: Any) -> IngestionWork:
        self.calls.append("record_submission")
        return replace(
            work,
            submission_started_at="2026-11-25T00:00:00Z",
            indexing_deadline_at="2026-11-25T00:15:00Z",
        )

    def schedule_reconciliation(self, **_: Any) -> IngestionWork:
        self.calls.append("reconcile")
        return _work()

    def schedule_retry(self, **_: Any) -> IngestionWork:
        self.calls.append("retry")
        return _work()

    def fail_terminal(self, **_: Any) -> object:
        self.calls.append("fail")
        return object()


class _SourcePreparer:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def prepare(self, **_: Any) -> ImmutableSourceEvidence:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return _evidence()


class _Documents:
    def __init__(self, *, status: DirectDocumentStatus, submit: DirectDocumentStatus | None = None) -> None:
        self.status = status
        self.submit_status = submit or status
        self.status_calls = 0
        self.submit_calls = 0

    def get_status(self, **_: Any) -> DirectDocumentResult:
        self.status_calls += 1
        return self._result(self.status)

    def submit(self, **_: Any) -> DirectDocumentResult:
        self.submit_calls += 1
        return self._result(self.submit_status)

    @staticmethod
    def _result(status: DirectDocumentStatus) -> DirectDocumentResult:
        evidence = (
            VerifiedIndexingEvidence("kb", "ds", DOCUMENT_ID, "s3://documents/source")
            if status is DirectDocumentStatus.INDEXED
            else None
        )
        return DirectDocumentResult(status=status, evidence=evidence)


def _worker(
    repository: _Repository,
    source: _SourcePreparer,
    documents: _Documents,
    **settings: Any,
) -> DurableIngestionWorker:
    return DurableIngestionWorker(
        repository=repository,  # type: ignore[arg-type]
        source_preparer=source,  # type: ignore[arg-type]
        documents=documents,  # type: ignore[arg-type]
        settings=_settings(**settings),
    )


def test_worker_is_disabled_by_default_without_repository_query() -> None:
    repository = _Repository((_work(),))

    report = _worker(
        repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.MISSING),
        durable_ingestion_worker_enabled=False,
    ).process_due_work(worker_id="worker-a", now=NOW)

    assert not report.enabled
    assert repository.calls == []


def test_worker_claims_prepares_reconciles_and_authorizes_indexed_document() -> None:
    repository = _Repository((_work(DocumentLifecycleState.UPLOAD_ACCEPTED),))
    documents = _Documents(status=DirectDocumentStatus.MISSING, submit=DirectDocumentStatus.INDEXED)

    report = _worker(repository, _SourcePreparer(), documents).process_due_work(worker_id="worker-a", now=NOW)

    assert report.claimed == 1
    assert report.authorized == 1
    assert repository.calls == [
        "query",
        "promote",
        "claim",
        "record_source",
        "record_submission",
        "authorize",
    ]
    assert documents.status_calls == 1
    assert documents.submit_calls == 1


def test_worker_reconciles_indexed_status_without_resubmission() -> None:
    repository = _Repository((_work(),))
    documents = _Documents(status=DirectDocumentStatus.INDEXED)

    report = _worker(repository, _SourcePreparer(), documents).process_due_work(worker_id="worker-a", now=NOW)

    assert report.authorized == 1
    assert "record_submission" in repository.calls
    assert documents.submit_calls == 0


def test_worker_reconciles_processing_and_retries_temporary_source_failures() -> None:
    processing_repository = _Repository((_work(),))
    processing = _worker(
        processing_repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.PROCESSING),
    ).process_due_work(worker_id="worker-a", now=NOW)
    temporary_repository = _Repository((_work(),))
    temporary = _worker(
        temporary_repository,
        _SourcePreparer(SourcePreparationUnavailable()),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", now=NOW)

    assert processing.retried == 1
    assert "record_submission" in processing_repository.calls
    assert "reconcile" in processing_repository.calls
    assert "retry" not in processing_repository.calls
    assert temporary.retried == 1
    assert temporary_repository.calls == ["query", "claim", "retry"]


def test_worker_fails_closed_for_partial_or_integrity_conflict() -> None:
    partial_repository = _Repository((_work(),))
    partial = _worker(
        partial_repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.PARTIAL),
    ).process_due_work(worker_id="worker-a", now=NOW)
    conflict_repository = _Repository((_work(),))
    conflict = _worker(
        conflict_repository,
        _SourcePreparer(SourceIntegrityConflict()),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", now=NOW)

    assert partial.failed == 1
    assert "fail" in partial_repository.calls
    assert conflict.failed == 1
    assert conflict_repository.calls == ["query", "claim", "fail"]


def test_worker_recovers_expired_lease_and_stops_before_low_remaining_time() -> None:
    expired = _work(
        DocumentLifecycleState.INDEXING,
        lease_expires_at="2026-11-24T23:59:59Z",
    )
    recovered_repository = _Repository((expired,))
    recovered = _worker(
        recovered_repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", now=NOW)
    timed_repository = _Repository((_work(),))
    timed = _worker(
        timed_repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", remaining_millis=lambda: 1, now=NOW)

    assert recovered.recovered == 1
    assert recovered_repository.calls == ["query", "recover"]
    assert timed.stopped_for_time
    assert timed_repository.calls == []


def test_worker_terminally_fails_final_expired_lease() -> None:
    exhausted = _work(
        DocumentLifecycleState.INDEXING,
        attempt_count=3,
        lease_expires_at="2026-11-24T23:59:59Z",
    )
    repository = _Repository((exhausted,))

    report = _worker(
        repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", now=NOW)

    assert report.failed == 1
    assert repository.calls == ["query", "fail_expired"]


def test_worker_stops_between_external_operations_and_releases_its_lease() -> None:
    repository = _Repository((_work(),))
    remaining = iter((20_000, 20_000, 20_000, 20_000, 1))

    report = _worker(
        repository,
        _SourcePreparer(),
        _Documents(status=DirectDocumentStatus.MISSING),
    ).process_due_work(worker_id="worker-a", remaining_millis=lambda: next(remaining), now=NOW)

    assert report.stopped_for_time
    assert repository.calls == ["query", "claim", "retry"]


def test_conditional_claim_conflict_never_submits_or_authorizes() -> None:
    repository = _Repository((_work(),), claim_error=IngestionWorkConflict())
    documents = _Documents(status=DirectDocumentStatus.MISSING)

    report = _worker(repository, _SourcePreparer(), documents).process_due_work(worker_id="worker-a", now=NOW)

    assert report.skipped == 1
    assert documents.status_calls == 0
    assert documents.submit_calls == 0


def test_expired_pending_deadline_fails_without_bedrock_calls() -> None:
    work = _work(
        attempt_count=10,
        submission_started_at="2026-11-24T23:40:00Z",
        indexing_deadline_at="2026-11-24T23:55:00Z",
    )
    repository = _Repository((work,))
    source = _SourcePreparer()
    documents = _Documents(status=DirectDocumentStatus.MISSING)

    report = _worker(repository, source, documents).process_due_work(worker_id="worker-a", now=NOW)

    assert report.failed == 1
    assert repository.calls == ["query", "claim", "fail"]
    assert source.calls == 0
    assert documents.status_calls == 0
    assert documents.submit_calls == 0


def test_expired_deadline_fails_even_below_attempt_limit() -> None:
    work = _work(
        DocumentLifecycleState.INDEXING,
        attempt_count=1,
        lease_expires_at="2026-11-24T23:59:59Z",
        submission_started_at="2026-11-24T23:40:00Z",
        indexing_deadline_at="2026-11-24T23:55:00Z",
    )
    repository = _Repository((work,))
    documents = _Documents(status=DirectDocumentStatus.MISSING)

    report = _worker(repository, _SourcePreparer(), documents).process_due_work(worker_id="worker-a", now=NOW)

    assert report.failed == 1
    assert repository.calls == ["query", "fail_expired"]
    assert documents.submit_calls == 0
