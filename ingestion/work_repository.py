"""Conditional DynamoDB persistence for durable per-document indexing work."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from ingestion.dynamodb_lifecycle import _record
from ingestion.immutable_source import ImmutableSourceEvidence
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.work import (
    WORK_INDEX_NAME,
    WORK_INDEX_PARTITION_KEY,
    IngestionWork,
    IngestionWorkError,
    utc_timestamp,
)
from rag.models import TrustedAccessContext


class IngestionWorkRepositoryError(RuntimeError):
    """Sanitized persistence failure for durable ingestion work."""


class IngestionWorkConflict(IngestionWorkRepositoryError):
    """The lifecycle version, owner, lease, or work identity no longer matches."""


class DynamoDbWorkClient(Protocol):
    def get_item(self, **kwargs: Any) -> Mapping[str, Any]: ...

    def query(self, **kwargs: Any) -> Mapping[str, Any]: ...

    def update_item(self, **kwargs: Any) -> Mapping[str, Any]: ...


class IngestionWorkRepository:
    """Lease work only from authenticated, conditionally-versioned lifecycle rows."""

    _MAX_QUERY_PAGES = 3

    def __init__(self, *, client: DynamoDbWorkClient, table_name: str) -> None:
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError("Lifecycle table name is required.")
        self._client = client
        self._table_name = table_name

    def register_existing_upload(
        self,
        *,
        document_id: str,
        access_context: TrustedAccessContext,
        expected_version: int,
        now: str,
    ) -> IngestionWork:
        """Atomically add durable work for one exact UPLOAD_ACCEPTED record."""

        _require_timestamp(now)
        record = self._read_owned_record(document_id, access_context)
        if record.version != expected_version or record.state is not DocumentLifecycleState.UPLOAD_ACCEPTED:
            raise IngestionWorkConflict("Document is not eligible for indexing work.")
        work = self._work_for(record, now)
        if record.ingestion_operation_id:
            return work
        return self._update_to_work(
            record=record,
            work=work,
            condition_extra="attribute_not_exists(ingestion_operation_id)",
            now=now,
        )

    def query_due_work(self, *, now: str, limit: int = 20) -> tuple[IngestionWork, ...]:
        """Read a bounded number of due GSI candidates, skipping malformed stale rows."""

        _require_timestamp(now)
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Work query limit is invalid.")

        work: list[IngestionWork] = []
        exclusive_start_key: Mapping[str, Any] | None = None
        for _ in range(self._MAX_QUERY_PAGES):
            request: dict[str, Any] = {
                "TableName": self._table_name,
                "IndexName": WORK_INDEX_NAME,
                "KeyConditionExpression": (
                    "ingestion_work_pk = :work_pk AND ingestion_work_sk <= :work_before"
                ),
                "ExpressionAttributeValues": {
                    ":work_pk": {"S": WORK_INDEX_PARTITION_KEY},
                    ":work_before": {"S": f"{now}~"},
                },
                "Limit": limit - len(work),
            }
            if exclusive_start_key is not None:
                request["ExclusiveStartKey"] = exclusive_start_key
            try:
                response = self._client.query(**request)
            except Exception as exc:
                raise IngestionWorkRepositoryError("Pending ingestion work is unavailable.") from exc
            items = response.get("Items") if isinstance(response, Mapping) else None
            if not isinstance(items, list):
                raise IngestionWorkRepositoryError("Pending ingestion work is invalid.")
            for item in items:
                record = _record(item) if isinstance(item, Mapping) else None
                if record is None:
                    continue
                try:
                    candidate = self._work_for(record, now)
                except (IngestionWorkConflict, IngestionWorkError):
                    continue
                if candidate.index_sort_key <= f"{now}~":
                    work.append(candidate)
                    if len(work) == limit:
                        return tuple(work)
            continuation = response.get("LastEvaluatedKey") if isinstance(response, Mapping) else None
            if continuation is None:
                break
            if not isinstance(continuation, Mapping):
                raise IngestionWorkRepositoryError("Pending ingestion work pagination is invalid.")
            exclusive_start_key = continuation
        return tuple(work)

    def promote_pending(self, *, work: IngestionWork, now: str) -> IngestionWork:
        """Advance registered work to INGESTION_PENDING before a worker claim."""

        _require_timestamp(now)
        self._require_state(work, DocumentLifecycleState.UPLOAD_ACCEPTED)
        return self._update_work(
            work=work,
            next_state=DocumentLifecycleState.INGESTION_PENDING,
            next_version=work.lifecycle_version + 1,
            update_expression=(
                "SET #state = :next_state, #version = :next_version, "
                "ingestion_work_sk = :work_sk, ingestion_next_attempt_at = :next_attempt, "
                "updated_at = :updated_at"
            ),
            values={
                ":next_state": {"S": DocumentLifecycleState.INGESTION_PENDING.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":work_sk": {"S": self._work_sort_key(now, work.document_id)},
                ":next_attempt": {"S": now},
                ":updated_at": {"S": now},
            },
            condition_extra=(
                "attribute_not_exists(ingestion_lease_owner) AND ingestion_next_attempt_at <= :now"
            ),
            condition_values={":now": {"S": now}},
        )

    def claim(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: str,
        lease_seconds: int,
        max_attempts: int,
    ) -> IngestionWork:
        """Atomically claim due work; stale GSI candidates cannot bypass conditions."""

        _require_timestamp(now)
        self._require_state(work, DocumentLifecycleState.INGESTION_PENDING)
        if not isinstance(worker_id, str) or not worker_id or lease_seconds < 1 or max_attempts < 1:
            raise ValueError("Ingestion work claim is invalid.")
        if work.attempt_count >= max_attempts and not work.submission_started_at:
            raise IngestionWorkConflict("Ingestion retry budget is exhausted.")
        lease_expires_at = utc_timestamp_from(now, lease_seconds)
        return self._update_work(
            work=work,
            next_state=DocumentLifecycleState.INDEXING,
            next_version=work.lifecycle_version + 1,
            update_expression=(
                "SET #state = :next_state, #version = :next_version, "
                "ingestion_lease_owner = :new_lease_owner, "
                "ingestion_lease_expires_at = :lease_expires_at, "
                "ingestion_attempt_count = ingestion_attempt_count + :one, "
                "ingestion_work_sk = :work_sk, ingestion_next_attempt_at = :next_attempt, "
                "updated_at = :updated_at"
            ),
            values={
                ":next_state": {"S": DocumentLifecycleState.INDEXING.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":new_lease_owner": {"S": worker_id},
                ":lease_expires_at": {"S": lease_expires_at},
                ":one": {"N": "1"},
                ":work_sk": {"S": self._work_sort_key(lease_expires_at, work.document_id)},
                ":next_attempt": {"S": lease_expires_at},
                ":updated_at": {"S": now},
                ":max_attempts": {"N": str(max_attempts)},
            },
            condition_extra=(
                "attribute_not_exists(ingestion_lease_owner) "
                "AND ingestion_next_attempt_at <= :now "
                "AND (ingestion_attempt_count < :max_attempts "
                "OR attribute_exists(ingestion_submission_started_at))"
            ),
            condition_values={":now": {"S": now}},
        )

    def recover_expired_lease(
        self,
        *,
        work: IngestionWork,
        now: str,
        max_attempts: int,
    ) -> IngestionWork:
        """Release one expired lease only when its retry/deadline window is still valid."""

        _require_timestamp(now)
        self._require_state(work, DocumentLifecycleState.INDEXING)
        if not work.lease_owner or not work.lease_expires_at:
            raise IngestionWorkConflict("Ingestion work has no active lease.")
        if _must_terminal_after_expiry(work, now, max_attempts):
            raise IngestionWorkConflict("Expired ingestion lease has reached its terminal boundary.")
        return self._recover_expired_to_pending(work=work, now=now)

    def fail_expired_lease(
        self,
        *,
        work: IngestionWork,
        now: str,
        max_attempts: int,
    ) -> DocumentLifecycleRecord:
        """Terminally fail an expired final attempt or expired indexing deadline."""

        _require_timestamp(now)
        self._require_state(work, DocumentLifecycleState.INDEXING)
        if (
            not work.lease_owner
            or not work.lease_expires_at
            or not _must_terminal_after_expiry(work, now, max_attempts)
        ):
            raise IngestionWorkConflict("Expired ingestion work is not terminal.")
        return self._complete_expired_terminal(work=work, now=now)

    def schedule_retry(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        next_attempt_at: str,
        max_attempts: int,
        now: str,
    ) -> IngestionWork:
        """Release a pre-submission temporary failure for bounded later processing."""

        _require_timestamp(now)
        _require_timestamp(next_attempt_at)
        self._require_active_lease(work, worker_id, now)
        if work.attempt_count >= max_attempts:
            raise IngestionWorkConflict("Ingestion retry budget is exhausted.")
        return self._release_to_pending(
            work=work,
            worker_id=worker_id,
            next_attempt_at=next_attempt_at,
            now=now,
        )

    def record_immutable_source(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        evidence: ImmutableSourceEvidence,
        now: str,
    ) -> IngestionWork:
        """Persist exact source evidence using an unexpired matching worker lease."""

        _require_timestamp(now)
        self._require_active_lease(work, worker_id, now)
        if not isinstance(evidence, ImmutableSourceEvidence):
            raise ValueError("Immutable source evidence is required.")
        expected_source_key = (
            f"novamind-documents/tenants/{work.tenant_id}/owners/{work.owner_id}/"
            f"documents/{work.document_id}/immutable/{work.operation_id}/"
            f"{work.content_sha256}/{work.filename}"
        )
        if (
            evidence.source_key != expected_source_key
            or evidence.metadata_key != f"{expected_source_key}.metadata.json"
            or evidence.source_sha256 != work.content_sha256
        ):
            raise IngestionWorkConflict("Immutable source evidence is not canonical.")
        expected = (
            evidence.source_key,
            evidence.source_version,
            evidence.source_sha256,
            evidence.metadata_key,
            evidence.metadata_version,
            evidence.metadata_sha256,
        )
        existing = _source_values(work)
        if any(value is not None for value in existing):
            if existing == expected:
                return work
            raise IngestionWorkConflict("Immutable source evidence conflicts with existing work.")

        values = self._base_values(work)
        values.update(self._expected_values(work))
        values.update(
            {
                ":source_key": {"S": evidence.source_key},
                ":source_version": {"S": evidence.source_version},
                ":source_sha256": {"S": evidence.source_sha256},
                ":metadata_key": {"S": evidence.metadata_key},
                ":metadata_version": {"S": evidence.metadata_version},
                ":metadata_sha256": {"S": evidence.metadata_sha256},
                ":lease_owner": {"S": worker_id},
                ":now": {"S": now},
                ":updated_at": {"S": now},
            },
        )
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": work.document_id}},
                UpdateExpression=(
                    "SET immutable_source_key = :source_key, "
                    "immutable_source_version = :source_version, "
                    "immutable_source_sha256 = :source_sha256, "
                    "immutable_metadata_key = :metadata_key, "
                    "immutable_metadata_version = :metadata_version, "
                    "immutable_metadata_sha256 = :metadata_sha256, updated_at = :updated_at"
                ),
                ConditionExpression=(
                    self._base_condition()
                    + " AND ingestion_lease_owner = :lease_owner"
                    + " AND ingestion_lease_expires_at > :now"
                    + " AND attribute_not_exists(immutable_source_key)"
                    + " AND attribute_not_exists(immutable_source_version)"
                    + " AND attribute_not_exists(immutable_source_sha256)"
                    + " AND attribute_not_exists(immutable_metadata_key)"
                    + " AND attribute_not_exists(immutable_metadata_version)"
                    + " AND attribute_not_exists(immutable_metadata_sha256)"
                ),
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Immutable source evidence conflicted.")
        result = self._result_work(response, now)
        if _source_values(result) != expected:
            raise IngestionWorkRepositoryError("Immutable source evidence is invalid.")
        return result

    def record_submission_started(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        indexing_deadline_at: str,
        now: str,
    ) -> IngestionWork:
        """Persist one bounded post-submit reconciliation deadline without changing its token."""

        _require_timestamp(now)
        _require_timestamp(indexing_deadline_at)
        if indexing_deadline_at <= now:
            raise ValueError("Indexing deadline must be in the future.")
        self._require_active_lease(work, worker_id, now)
        if not work.has_complete_immutable_source:
            raise IngestionWorkConflict("Immutable source evidence is required before submission.")
        values = self._base_values(work)
        values.update(self._expected_values(work))
        values.update(
            {
                ":lease_owner": {"S": worker_id},
                ":now": {"S": now},
                ":submission_started_at": {"S": now},
                ":indexing_deadline_at": {"S": indexing_deadline_at},
                ":updated_at": {"S": now},
            },
        )
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": work.document_id}},
                UpdateExpression=(
                    "SET ingestion_submission_started_at = if_not_exists("
                    "ingestion_submission_started_at, :submission_started_at), "
                    "ingestion_indexing_deadline_at = if_not_exists("
                    "ingestion_indexing_deadline_at, :indexing_deadline_at), "
                    "updated_at = :updated_at"
                ),
                ConditionExpression=(
                    self._base_condition()
                    + " AND ingestion_lease_owner = :lease_owner"
                    + " AND ingestion_lease_expires_at > :now"
                    + " AND attribute_exists(immutable_source_key)"
                    + " AND attribute_exists(immutable_source_version)"
                    + " AND attribute_exists(immutable_source_sha256)"
                    + " AND attribute_exists(immutable_metadata_key)"
                    + " AND attribute_exists(immutable_metadata_version)"
                    + " AND attribute_exists(immutable_metadata_sha256)"
                ),
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Document submission reconciliation conflicted.")
        result = self._result_work(response, now)
        if not result.submission_started_at or not result.indexing_deadline_at:
            raise IngestionWorkRepositoryError("Document indexing deadline evidence is invalid.")
        return result

    def schedule_reconciliation(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        next_attempt_at: str,
        now: str,
    ) -> IngestionWork:
        """Release submitted work for status-first reconciliation until its deadline."""

        _require_timestamp(now)
        _require_timestamp(next_attempt_at)
        self._require_active_lease(work, worker_id, now)
        if not _has_live_indexing_deadline(work, now):
            raise IngestionWorkConflict("Document indexing deadline has expired.")
        return self._release_to_pending(
            work=work,
            worker_id=worker_id,
            next_attempt_at=next_attempt_at,
            now=now,
        )

    def authorize_indexed(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        verified_status: str,
        now: str,
    ) -> DocumentLifecycleRecord:
        """Authorize only after exact indexed status and canonical immutable source evidence."""

        _require_timestamp(now)
        self._require_active_lease(work, worker_id, now)
        if verified_status != "INDEXED":
            raise ValueError("Document indexing success is not verified.")
        if not work.has_complete_immutable_source:
            raise IngestionWorkConflict("Canonical immutable source evidence is required.")
        return self._complete_terminal(
            work=work,
            worker_id=worker_id,
            target=DocumentLifecycleState.AUTHORIZED,
            now=now,
        )

    def fail_terminal(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: str,
    ) -> DocumentLifecycleRecord:
        """Keep failed or partial indexing inaccessible and remove it from the work GSI."""

        _require_timestamp(now)
        self._require_active_lease(work, worker_id, now)
        return self._complete_terminal(
            work=work,
            worker_id=worker_id,
            target=DocumentLifecycleState.INGESTION_FAILED,
            now=now,
        )

    def _read_owned_record(
        self,
        document_id: str,
        access_context: TrustedAccessContext,
    ) -> DocumentLifecycleRecord:
        if not isinstance(access_context, TrustedAccessContext):
            raise ValueError("Trusted access context is required.")
        try:
            response = self._client.get_item(
                TableName=self._table_name,
                Key={"document_id": {"S": document_id}},
                ConsistentRead=True,
            )
        except Exception as exc:
            raise IngestionWorkRepositoryError("Document lifecycle is unavailable.") from exc
        item = response.get("Item") if isinstance(response, Mapping) else None
        record = _record(item) if isinstance(item, Mapping) else None
        if (
            record is None
            or record.document_id != document_id
            or record.tenant_id != access_context.tenant_id
            or record.owner_id != access_context.owner_id
        ):
            raise IngestionWorkConflict("Document lifecycle ownership does not match.")
        return record

    def _update_to_work(
        self,
        *,
        record: DocumentLifecycleRecord,
        work: IngestionWork,
        condition_extra: str,
        now: str,
    ) -> IngestionWork:
        values = self._registration_values(work)
        values.update(
            {
                ":expected_state": {"S": record.state.value},
                ":expected_version": {"N": str(record.version)},
                ":work_pk": {"S": WORK_INDEX_PARTITION_KEY},
                ":work_sk": {"S": work.index_sort_key},
                ":operation_id": {"S": work.operation_id},
                ":client_token": {"S": work.client_token},
                ":attempt_count": {"N": str(work.attempt_count)},
                ":next_attempt": {"S": work.next_attempt_at},
                ":updated_at": {"S": now},
            }
        )
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": record.document_id}},
                UpdateExpression=(
                    "SET ingestion_work_pk = :work_pk, ingestion_work_sk = :work_sk, "
                    "ingestion_operation_id = :operation_id, "
                    "ingestion_client_token = :client_token, "
                    "ingestion_attempt_count = :attempt_count, "
                    "ingestion_next_attempt_at = :next_attempt, updated_at = :updated_at"
                ),
                ConditionExpression=self._registration_condition() + f" AND {condition_extra}",
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Document work registration conflicted.")
        return self._result_work(response, now)

    def _update_work(
        self,
        *,
        work: IngestionWork,
        next_state: DocumentLifecycleState,
        next_version: int,
        update_expression: str,
        values: dict[str, dict[str, str]],
        condition_extra: str,
        condition_values: Mapping[str, Mapping[str, str]] | None = None,
    ) -> IngestionWork:
        expression_values = self._base_values(work)
        expression_values.update(self._expected_values(work))
        expression_values.update(values)
        if condition_values:
            expression_values.update(condition_values)
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": work.document_id}},
                UpdateExpression=update_expression,
                ConditionExpression=self._base_condition() + f" AND {condition_extra}",
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=expression_values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Document lifecycle transition conflicted.")
        result = self._result_record(response)
        if result.state is not next_state or result.version != next_version:
            raise IngestionWorkRepositoryError("Document lifecycle transition is invalid.")
        return self._work_for(result, expression_values[":updated_at"]["S"])

    def _recover_expired_to_pending(self, *, work: IngestionWork, now: str) -> IngestionWork:
        return self._update_work(
            work=work,
            next_state=DocumentLifecycleState.INGESTION_PENDING,
            next_version=work.lifecycle_version + 1,
            update_expression=(
                "SET #state = :next_state, #version = :next_version, "
                "ingestion_work_sk = :work_sk, ingestion_next_attempt_at = :next_attempt, "
                "updated_at = :updated_at REMOVE ingestion_lease_owner, ingestion_lease_expires_at"
            ),
            values={
                ":next_state": {"S": DocumentLifecycleState.INGESTION_PENDING.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":work_sk": {"S": self._work_sort_key(now, work.document_id)},
                ":next_attempt": {"S": now},
                ":updated_at": {"S": now},
                ":lease_owner": {"S": work.lease_owner or ""},
            },
            condition_extra=("ingestion_lease_owner = :lease_owner AND ingestion_lease_expires_at <= :now"),
            condition_values={":now": {"S": now}},
        )

    def _release_to_pending(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        next_attempt_at: str,
        now: str,
    ) -> IngestionWork:
        return self._update_work(
            work=work,
            next_state=DocumentLifecycleState.INGESTION_PENDING,
            next_version=work.lifecycle_version + 1,
            update_expression=(
                "SET #state = :next_state, #version = :next_version, "
                "ingestion_work_sk = :work_sk, ingestion_next_attempt_at = :next_attempt, "
                "updated_at = :updated_at REMOVE ingestion_lease_owner, ingestion_lease_expires_at"
            ),
            values={
                ":next_state": {"S": DocumentLifecycleState.INGESTION_PENDING.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":work_sk": {"S": self._work_sort_key(next_attempt_at, work.document_id)},
                ":next_attempt": {"S": next_attempt_at},
                ":updated_at": {"S": now},
                ":lease_owner": {"S": worker_id},
            },
            condition_extra=("ingestion_lease_owner = :lease_owner AND ingestion_lease_expires_at > :now"),
            condition_values={":now": {"S": now}},
        )

    def _complete_terminal(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        target: DocumentLifecycleState,
        now: str,
    ) -> DocumentLifecycleRecord:
        values = self._base_values(work)
        values.update(self._expected_values(work))
        values.update(
            {
                ":target": {"S": target.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":lease_owner": {"S": worker_id},
                ":now": {"S": now},
                ":updated_at": {"S": now},
            }
        )
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": work.document_id}},
                UpdateExpression=(
                    "SET #state = :target, #version = :next_version, updated_at = :updated_at "
                    "REMOVE ingestion_work_pk, ingestion_work_sk, ingestion_lease_owner, "
                    "ingestion_lease_expires_at, ingestion_next_attempt_at"
                ),
                ConditionExpression=(
                    self._base_condition()
                    + " AND ingestion_lease_owner = :lease_owner"
                    + " AND ingestion_lease_expires_at > :now"
                ),
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Document terminal transition conflicted.")
        result = self._result_record(response)
        if result.state is not target or result.version != work.lifecycle_version + 1:
            raise IngestionWorkRepositoryError("Document terminal transition is invalid.")
        return result

    def _complete_expired_terminal(
        self,
        *,
        work: IngestionWork,
        now: str,
    ) -> DocumentLifecycleRecord:
        values = self._base_values(work)
        values.update(self._expected_values(work))
        values.update(
            {
                ":target": {"S": DocumentLifecycleState.INGESTION_FAILED.value},
                ":next_version": {"N": str(work.lifecycle_version + 1)},
                ":lease_owner": {"S": work.lease_owner or ""},
                ":now": {"S": now},
                ":updated_at": {"S": now},
            }
        )
        try:
            response = self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": work.document_id}},
                UpdateExpression=(
                    "SET #state = :target, #version = :next_version, updated_at = :updated_at "
                    "REMOVE ingestion_work_pk, ingestion_work_sk, ingestion_lease_owner, "
                    "ingestion_lease_expires_at, ingestion_next_attempt_at"
                ),
                ConditionExpression=(
                    self._base_condition()
                    + " AND ingestion_lease_owner = :lease_owner"
                    + " AND ingestion_lease_expires_at <= :now"
                ),
                ExpressionAttributeNames={"#state": "state", "#version": "version"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            self._raise_transition_error(exc, "Expired document terminal transition conflicted.")
        result = self._result_record(response)
        if (
            result.state is not DocumentLifecycleState.INGESTION_FAILED
            or result.version != work.lifecycle_version + 1
        ):
            raise IngestionWorkRepositoryError("Expired document terminal transition is invalid.")
        return result

    @staticmethod
    def _work_sort_key(next_attempt_at: str, document_id: str) -> str:
        _require_timestamp(next_attempt_at)
        return f"{next_attempt_at}#{document_id}"

    @staticmethod
    def _require_state(work: IngestionWork, state: DocumentLifecycleState) -> None:
        if not isinstance(work, IngestionWork) or work.lifecycle_state is not state:
            raise IngestionWorkConflict("Document lifecycle state does not permit this operation.")

    def _require_active_lease(self, work: IngestionWork, worker_id: str, now: str) -> None:
        self._require_state(work, DocumentLifecycleState.INDEXING)
        if (
            not isinstance(worker_id, str)
            or not worker_id
            or work.lease_owner != worker_id
            or not work.lease_expires_at
            or work.lease_expires_at <= now
        ):
            raise IngestionWorkConflict("Document work lease does not match or has expired.")

    @staticmethod
    def _base_condition() -> str:
        return (
            "document_id = :document_id AND tenant_id = :tenant_id AND owner_id = :owner_id "
            "AND #state = :expected_state AND #version = :expected_version "
            "AND staging_key = :staging_key AND staging_version = :staging_version "
            "AND content_sha256 = :content_sha256 AND ingestion_operation_id = :operation_id "
            "AND ingestion_client_token = :client_token"
        )

    @staticmethod
    def _registration_condition() -> str:
        return (
            "document_id = :document_id AND tenant_id = :tenant_id AND owner_id = :owner_id "
            "AND #state = :expected_state AND #version = :expected_version "
            "AND staging_key = :staging_key AND staging_version = :staging_version "
            "AND content_sha256 = :content_sha256"
        )

    @staticmethod
    def _base_values(work: IngestionWork) -> dict[str, dict[str, str]]:
        return {
            ":document_id": {"S": work.document_id},
            ":tenant_id": {"S": work.tenant_id},
            ":owner_id": {"S": work.owner_id},
            ":staging_key": {"S": work.staging_key},
            ":staging_version": {"S": work.staging_version},
            ":content_sha256": {"S": work.content_sha256},
            ":operation_id": {"S": work.operation_id},
            ":client_token": {"S": work.client_token},
        }

    @staticmethod
    def _registration_values(work: IngestionWork) -> dict[str, dict[str, str]]:
        return {
            ":document_id": {"S": work.document_id},
            ":tenant_id": {"S": work.tenant_id},
            ":owner_id": {"S": work.owner_id},
            ":staging_key": {"S": work.staging_key},
            ":staging_version": {"S": work.staging_version},
            ":content_sha256": {"S": work.content_sha256},
        }

    @staticmethod
    def _expected_values(work: IngestionWork) -> dict[str, dict[str, str]]:
        return {
            ":expected_state": {"S": work.lifecycle_state.value},
            ":expected_version": {"N": str(work.lifecycle_version)},
        }

    @staticmethod
    def _raise_transition_error(exc: Exception, conflict_message: str) -> None:
        if _is_conditional_conflict(exc):
            raise IngestionWorkConflict(conflict_message) from exc
        raise IngestionWorkRepositoryError("Document lifecycle persistence is unavailable.") from exc

    def _work_for(self, record: DocumentLifecycleRecord, now: str) -> IngestionWork:
        try:
            return IngestionWork.from_lifecycle(record, next_attempt_at=now)
        except IngestionWorkError as exc:
            raise IngestionWorkConflict("Document upload evidence is incomplete.") from exc

    @staticmethod
    def _result_record(response: Mapping[str, Any]) -> DocumentLifecycleRecord:
        attributes = response.get("Attributes") if isinstance(response, Mapping) else None
        record = _record(attributes) if isinstance(attributes, Mapping) else None
        if record is None:
            raise IngestionWorkRepositoryError("Document lifecycle transition returned invalid data.")
        return record

    def _result_work(self, response: Mapping[str, Any], now: str) -> IngestionWork:
        return self._work_for(self._result_record(response), now)


def utc_timestamp_from(timestamp: str, seconds: int) -> str:
    """Derive an ISO-8601 deadline without accepting host-local time."""

    if not isinstance(seconds, int) or seconds < 1:
        raise ValueError("Ingestion deadline interval is invalid.")
    return utc_timestamp(_parse_timestamp(timestamp) + timedelta(seconds=seconds))


def _require_timestamp(value: str) -> None:
    _parse_timestamp(value)


def _parse_timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("Ingestion timestamp is invalid.")
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError as exc:
        raise ValueError("Ingestion timestamp is invalid.") from exc
    if (
        parsed.tzinfo is None
        or parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z") != value
    ):
        raise ValueError("Ingestion timestamp is invalid.")
    return parsed.astimezone(UTC)


def _has_live_indexing_deadline(work: IngestionWork, now: str) -> bool:
    return bool(work.submission_started_at and work.indexing_deadline_at and work.indexing_deadline_at > now)


def _must_terminal_after_expiry(work: IngestionWork, now: str, max_attempts: int) -> bool:
    if work.submission_started_at:
        return not _has_live_indexing_deadline(work, now)
    return work.attempt_count >= max_attempts


def _source_values(work: IngestionWork) -> tuple[str | None, ...]:
    return (
        work.immutable_source_key,
        work.immutable_source_version,
        work.immutable_source_sha256,
        work.immutable_metadata_key,
        work.immutable_metadata_version,
        work.immutable_metadata_sha256,
    )


def _is_conditional_conflict(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, Mapping) else None
    code = error.get("Code") if isinstance(error, Mapping) else None
    return code in {"ConditionalCheckFailedException", "TransactionCanceledException"} or (
        "ConditionalCheckFailedException" in type(exc).__name__
        or "ConditionalCheckFailedException" in str(exc)
    )
