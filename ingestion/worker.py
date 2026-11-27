"""Bounded, lease-based orchestration for future direct document indexing Lambda runs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from config import SETTINGS, Settings
from ingestion.direct_documents import (
    DirectDocumentResult,
    DirectDocumentStatus,
    DirectKnowledgeBaseDocumentService,
)
from ingestion.immutable_source import (
    ImmutableSourcePreparer,
    SourceIntegrityConflict,
    SourcePreparationUnavailable,
)
from ingestion.lifecycle import DocumentLifecycleState
from ingestion.work import IngestionWork, utc_timestamp
from ingestion.work_repository import (
    IngestionWorkConflict,
    IngestionWorkRepository,
    IngestionWorkRepositoryError,
    utc_timestamp_from,
)


@dataclass(frozen=True, slots=True)
class IngestionWorkerReport:
    """Aggregate-only result; no tenant, owner, document, or provider details."""

    enabled: bool
    scanned: int = 0
    claimed: int = 0
    authorized: int = 0
    retried: int = 0
    failed: int = 0
    recovered: int = 0
    skipped: int = 0
    stopped_for_time: bool = False


class DurableIngestionWorker:
    """Process bounded work without sleep loops or authorization bypasses."""

    def __init__(
        self,
        *,
        repository: IngestionWorkRepository,
        source_preparer: ImmutableSourcePreparer,
        documents: DirectKnowledgeBaseDocumentService,
        settings: Settings = SETTINGS,
    ) -> None:
        self._repository = repository
        self._source_preparer = source_preparer
        self._documents = documents
        self._settings = settings

    def process_due_work(
        self,
        *,
        worker_id: str,
        remaining_millis: Callable[[], int] | None = None,
        now: datetime | None = None,
    ) -> IngestionWorkerReport:
        """Perform at most one submit/status path per due record."""

        if not self._settings.durable_ingestion_worker_enabled:
            return IngestionWorkerReport(enabled=False)
        if not isinstance(worker_id, str) or not worker_id:
            raise ValueError("Ingestion worker identifier is required.")
        reference_now = _normalize_now(now)
        if self._time_exhausted(remaining_millis):
            return IngestionWorkerReport(enabled=True, stopped_for_time=True)

        try:
            due_work = self._repository.query_due_work(
                now=utc_timestamp(self._now(reference_now)),
                limit=self._settings.ingestion_worker_batch_size,
            )
        except IngestionWorkRepositoryError:
            return IngestionWorkerReport(enabled=True, skipped=1)
        if self._time_exhausted(remaining_millis):
            return IngestionWorkerReport(
                enabled=True,
                skipped=len(due_work),
                stopped_for_time=True,
            )

        report = IngestionWorkerReport(enabled=True)
        for work in due_work:
            if self._time_exhausted(remaining_millis):
                return _increment(report, stopped_for_time=True)
            report = _increment(report, scanned=1)
            report = self._process_one(
                work=work,
                worker_id=worker_id,
                remaining_millis=remaining_millis,
                reference_now=reference_now,
                report=report,
            )
        return report

    def _process_one(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        remaining_millis: Callable[[], int] | None,
        reference_now: datetime | None,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        current = self._now(reference_now)
        try:
            if work.lifecycle_state is DocumentLifecycleState.UPLOAD_ACCEPTED:
                work = self._repository.promote_pending(work=work, now=utc_timestamp(current))
            elif work.lifecycle_state is DocumentLifecycleState.INDEXING:
                if not _lease_expired(work, current):
                    return _increment(report, skipped=1)
                return self._recover_expired(
                    work=work,
                    reference_now=reference_now,
                    report=report,
                )
            if work.lifecycle_state is not DocumentLifecycleState.INGESTION_PENDING:
                return _increment(report, skipped=1)
            if self._time_exhausted(remaining_millis):
                return _increment(report, stopped_for_time=True)
            current = self._now(reference_now)
            work = self._repository.claim(
                work=work,
                worker_id=worker_id,
                now=utc_timestamp(current),
                lease_seconds=self._settings.ingestion_worker_lease_seconds,
                max_attempts=self._settings.ingestion_worker_max_attempts,
            )
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)

        report = _increment(report, claimed=1)
        now_text = utc_timestamp(self._now(reference_now))
        if work.indexing_deadline_at and work.indexing_deadline_at <= now_text:
            return self._fail_terminal(work=work, worker_id=worker_id, now=now_text, report=report)
        if self._time_exhausted(remaining_millis):
            return self._defer_leased(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        try:
            work = self._ensure_immutable_source(
                work=work,
                worker_id=worker_id,
                now=utc_timestamp(self._now(reference_now)),
            )
        except SourcePreparationUnavailable:
            return self._retry_or_fail(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        except (
            SourceIntegrityConflict,
            IngestionWorkConflict,
            IngestionWorkRepositoryError,
            ValueError,
        ):
            return self._fail_terminal(
                work=work,
                worker_id=worker_id,
                now=utc_timestamp(self._now(reference_now)),
                report=report,
            )

        if self._time_exhausted(remaining_millis):
            return self._defer_leased(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        current = self._now(reference_now)
        status = self._documents.get_status(work=work, worker_id=worker_id, now=current)
        if self._time_exhausted(remaining_millis):
            return self._defer_leased(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        if status.status is DirectDocumentStatus.MISSING:
            try:
                work = self._record_submission(
                    work=work,
                    worker_id=worker_id,
                    reference_now=reference_now,
                )
            except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
                return _increment(report, skipped=1)
            if self._time_exhausted(remaining_millis):
                return self._defer_leased(
                    work=work,
                    worker_id=worker_id,
                    reference_now=reference_now,
                    report=report,
                )
            current = self._now(reference_now)
            if work.indexing_deadline_at and work.indexing_deadline_at <= utc_timestamp(current):
                return self._fail_terminal(
                    work=work, worker_id=worker_id, now=utc_timestamp(current), report=report
                )
            status = self._documents.submit(work=work, worker_id=worker_id, now=current)
        elif status.confirmed_indexed or status.status is DirectDocumentStatus.PROCESSING:
            try:
                work = self._record_submission(
                    work=work,
                    worker_id=worker_id,
                    reference_now=reference_now,
                )
            except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
                return _increment(report, skipped=1)
        if self._time_exhausted(remaining_millis):
            return self._defer_leased(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        return self._resolve_document_result(
            work=work,
            worker_id=worker_id,
            reference_now=reference_now,
            result=status,
            report=report,
        )

    def _recover_expired(
        self,
        *,
        work: IngestionWork,
        reference_now: datetime | None,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        now = utc_timestamp(self._now(reference_now))
        try:
            if _expired_work_is_terminal(work, now, self._settings.ingestion_worker_max_attempts):
                self._repository.fail_expired_lease(
                    work=work,
                    now=now,
                    max_attempts=self._settings.ingestion_worker_max_attempts,
                )
                return _increment(report, failed=1)
            self._repository.recover_expired_lease(
                work=work,
                now=now,
                max_attempts=self._settings.ingestion_worker_max_attempts,
            )
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)
        return _increment(report, recovered=1)

    def _ensure_immutable_source(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: str,
    ) -> IngestionWork:
        if work.has_complete_immutable_source:
            return work
        if _source_evidence_state(work) == "partial":
            raise SourceIntegrityConflict("Immutable source evidence is incomplete.")
        prepared = self._source_preparer.prepare(work=work, worker_id=worker_id)
        return self._repository.record_immutable_source(
            work=work,
            worker_id=worker_id,
            evidence=prepared,
            now=now,
        )

    def _record_submission(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        reference_now: datetime | None,
    ) -> IngestionWork:
        if work.submission_started_at:
            return work
        current = self._now(reference_now)
        return self._repository.record_submission_started(
            work=work,
            worker_id=worker_id,
            indexing_deadline_at=utc_timestamp_from(
                utc_timestamp(current),
                self._settings.ingestion_worker_indexing_deadline_seconds,
            ),
            now=utc_timestamp(current),
        )

    def _resolve_document_result(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        reference_now: datetime | None,
        result: DirectDocumentResult,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        now = utc_timestamp(self._now(reference_now))
        if result.confirmed_indexed:
            return self._authorize(work=work, worker_id=worker_id, now=now, report=report)
        if result.status in {
            DirectDocumentStatus.FAILED,
            DirectDocumentStatus.MISSING,
            DirectDocumentStatus.PARTIAL,
            DirectDocumentStatus.CONFIGURATION_ERROR,
            DirectDocumentStatus.CLAIM_INVALID,
            DirectDocumentStatus.INVALID_RESPONSE,
        }:
            return self._fail_terminal(work=work, worker_id=worker_id, now=now, report=report)
        if work.submission_started_at:
            return self._reconcile_or_fail(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        return self._retry_or_fail(
            work=work,
            worker_id=worker_id,
            reference_now=reference_now,
            report=report,
        )

    def _authorize(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: str,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        try:
            self._repository.authorize_indexed(
                work=work,
                worker_id=worker_id,
                verified_status="INDEXED",
                now=now,
            )
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)
        return _increment(report, authorized=1)

    def _defer_leased(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        reference_now: datetime | None,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        if work.submission_started_at:
            report = self._reconcile_or_fail(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        else:
            report = self._retry_or_fail(
                work=work,
                worker_id=worker_id,
                reference_now=reference_now,
                report=report,
            )
        return _increment(report, stopped_for_time=True)

    def _reconcile_or_fail(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        reference_now: datetime | None,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        current = self._now(reference_now)
        now = utc_timestamp(current)
        if not work.indexing_deadline_at or work.indexing_deadline_at <= now:
            return self._fail_terminal(work=work, worker_id=worker_id, now=now, report=report)
        next_attempt = utc_timestamp(
            current + timedelta(seconds=self._settings.ingestion_worker_retry_delay_seconds)
        )
        try:
            self._repository.schedule_reconciliation(
                work=work,
                worker_id=worker_id,
                next_attempt_at=next_attempt,
                now=now,
            )
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)
        return _increment(report, retried=1)

    def _retry_or_fail(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        reference_now: datetime | None,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        current = self._now(reference_now)
        now = utc_timestamp(current)
        if work.attempt_count >= self._settings.ingestion_worker_max_attempts:
            return self._fail_terminal(work=work, worker_id=worker_id, now=now, report=report)
        next_attempt = utc_timestamp(
            current
            + timedelta(seconds=self._settings.ingestion_worker_retry_delay_seconds * work.attempt_count)
        )
        try:
            self._repository.schedule_retry(
                work=work,
                worker_id=worker_id,
                next_attempt_at=next_attempt,
                max_attempts=self._settings.ingestion_worker_max_attempts,
                now=now,
            )
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)
        return _increment(report, retried=1)

    def _fail_terminal(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: str,
        report: IngestionWorkerReport,
    ) -> IngestionWorkerReport:
        try:
            self._repository.fail_terminal(work=work, worker_id=worker_id, now=now)
        except (IngestionWorkConflict, IngestionWorkRepositoryError, ValueError):
            return _increment(report, skipped=1)
        return _increment(report, failed=1)

    @staticmethod
    def _now(reference_now: datetime | None) -> datetime:
        return reference_now or datetime.now(UTC)

    def _time_exhausted(self, remaining_millis: Callable[[], int] | None) -> bool:
        if remaining_millis is None:
            return False
        try:
            remaining = remaining_millis()
        except Exception:
            return True
        return (
            not isinstance(remaining, int)
            or remaining <= self._settings.ingestion_worker_min_remaining_millis
        )


def _normalize_now(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("Ingestion worker timestamp must be timezone-aware.")
    return value.astimezone(UTC)


def _source_evidence_state(work: IngestionWork) -> str:
    fields = (
        work.immutable_source_key,
        work.immutable_source_version,
        work.immutable_source_sha256,
        work.immutable_metadata_key,
        work.immutable_metadata_version,
        work.immutable_metadata_sha256,
    )
    if all(isinstance(value, str) and value for value in fields):
        return "complete"
    if any(value is not None for value in fields):
        return "partial"
    return "absent"


def _lease_expired(work: IngestionWork, now: datetime) -> bool:
    if not work.lease_expires_at:
        return True
    try:
        expiry = datetime.fromisoformat(work.lease_expires_at.removesuffix("Z") + "+00:00")
    except ValueError:
        return True
    return expiry <= now.astimezone(UTC)


def _expired_work_is_terminal(work: IngestionWork, now: str, max_attempts: int) -> bool:
    if work.submission_started_at:
        return not work.indexing_deadline_at or work.indexing_deadline_at <= now
    return work.attempt_count >= max_attempts


def _increment(report: IngestionWorkerReport, **increments: bool | int) -> IngestionWorkerReport:
    values = {
        "enabled": report.enabled,
        "scanned": report.scanned,
        "claimed": report.claimed,
        "authorized": report.authorized,
        "retried": report.retried,
        "failed": report.failed,
        "recovered": report.recovered,
        "skipped": report.skipped,
        "stopped_for_time": report.stopped_for_time,
    }
    for key, amount in increments.items():
        if key == "stopped_for_time":
            values[key] = bool(amount)
        else:
            values[key] += int(amount)
    return IngestionWorkerReport(**values)
