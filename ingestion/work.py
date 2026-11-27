"""Typed, durable work metadata for one private-document indexing operation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState

WORK_INDEX_NAME = "PendingIngestionIndex"
WORK_INDEX_PARTITION_KEY = "D3-INDEX"


class IngestionWorkError(ValueError):
    """Raised when durable indexing work is incomplete or untrusted."""


def utc_timestamp(value: datetime | None = None) -> str:
    """Return a lexically sortable UTC timestamp for DynamoDB work ordering."""

    timestamp = value or datetime.now(UTC)
    if timestamp.tzinfo is None:
        raise IngestionWorkError("Ingestion work timestamps must be timezone-aware.")
    return timestamp.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def work_sort_key(next_attempt_at: str, document_id: str) -> str:
    if not _is_sortable_utc_timestamp(next_attempt_at):
        raise IngestionWorkError("Ingestion retry timestamp is invalid.")
    if not isinstance(document_id, str) or not document_id:
        raise IngestionWorkError("Document identifier is invalid.")
    return f"{next_attempt_at}#{document_id}"


def stable_operation_identifiers(
    *,
    document_id: str,
    staging_version: str,
    content_sha256: str,
) -> tuple[str, str]:
    """Derive durable, non-secret identifiers from immutable upload evidence."""

    material = "\n".join(("novamind-d3-index-v1", document_id, staging_version, content_sha256))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return (f"d3-index-{digest[:32]}", digest)


@dataclass(frozen=True, slots=True)
class IngestionWork:
    """Server-derived work state; never construct it from browser values."""

    document_id: str
    tenant_id: str
    owner_id: str
    lifecycle_state: DocumentLifecycleState
    lifecycle_version: int
    staging_key: str
    staging_version: str
    content_sha256: str
    filename: str
    content_type: str
    size_bytes: int
    uploaded_at: str
    operation_id: str
    client_token: str
    attempt_count: int
    next_attempt_at: str
    lease_owner: str | None = None
    lease_expires_at: str | None = None
    immutable_source_key: str | None = None
    immutable_source_version: str | None = None
    immutable_source_sha256: str | None = None
    immutable_metadata_key: str | None = None
    immutable_metadata_version: str | None = None
    immutable_metadata_sha256: str | None = None
    submission_started_at: str | None = None
    indexing_deadline_at: str | None = None

    def __post_init__(self) -> None:
        if (
            not all(
                isinstance(value, str) and value
                for value in (
                    self.document_id,
                    self.tenant_id,
                    self.owner_id,
                    self.staging_key,
                    self.staging_version,
                    self.content_sha256,
                    self.filename,
                    self.content_type,
                    self.uploaded_at,
                    self.operation_id,
                    self.client_token,
                    self.next_attempt_at,
                )
            )
            or self.lifecycle_state
            not in {
                DocumentLifecycleState.UPLOAD_ACCEPTED,
                DocumentLifecycleState.INGESTION_PENDING,
                DocumentLifecycleState.INDEXING,
            }
            or type(self.lifecycle_version) is not int
            or self.lifecycle_version < 1
            or type(self.attempt_count) is not int
            or self.attempt_count < 0
            or type(self.size_bytes) is not int
            or not 1 <= self.size_bytes <= 3 * 1024 * 1024
            or len(self.content_sha256) != 64
            or any(character not in "0123456789abcdef" for character in self.content_sha256)
            or bool(self.lease_owner) != bool(self.lease_expires_at)
            or not _is_sortable_utc_timestamp(self.next_attempt_at)
            or (self.lease_expires_at is not None and not _is_sortable_utc_timestamp(self.lease_expires_at))
        ):
            raise IngestionWorkError("Ingestion work is invalid.")
        immutable_fields = (
            self.immutable_source_key,
            self.immutable_source_version,
            self.immutable_source_sha256,
            self.immutable_metadata_key,
            self.immutable_metadata_version,
            self.immutable_metadata_sha256,
        )
        if any(value is not None for value in immutable_fields) and (
            any(not isinstance(value, str) or not value for value in immutable_fields)
            or len(self.immutable_source_sha256 or "") != 64
            or len(self.immutable_metadata_sha256 or "") != 64
        ):
            raise IngestionWorkError("Immutable source evidence is invalid.")
        if bool(self.submission_started_at) != bool(self.indexing_deadline_at):
            raise IngestionWorkError("Document indexing deadline evidence is invalid.")
        if any(
            value is not None and (not isinstance(value, str) or not value)
            for value in (self.submission_started_at, self.indexing_deadline_at)
        ):
            raise IngestionWorkError("Document indexing deadline evidence is invalid.")
        if self.submission_started_at and (
            not _is_sortable_utc_timestamp(self.submission_started_at)
            or not _is_sortable_utc_timestamp(self.indexing_deadline_at or "")
            or self.indexing_deadline_at <= self.submission_started_at
        ):
            raise IngestionWorkError("Document indexing deadline evidence is invalid.")

    @property
    def index_sort_key(self) -> str:
        return work_sort_key(self.next_attempt_at, self.document_id)

    @classmethod
    def from_lifecycle(
        cls,
        record: DocumentLifecycleRecord,
        *,
        next_attempt_at: str,
    ) -> IngestionWork:
        if (
            record.state
            not in {
                DocumentLifecycleState.UPLOAD_ACCEPTED,
                DocumentLifecycleState.INGESTION_PENDING,
                DocumentLifecycleState.INDEXING,
            }
            or not record.staging_key
            or not record.staging_version
            or not record.content_sha256
            or not record.filename
            or not record.content_type
            or record.size_bytes is None
            or not record.uploaded_at
        ):
            raise IngestionWorkError("Verified upload evidence is required for indexing work.")
        operation_id, client_token = stable_operation_identifiers(
            document_id=record.document_id,
            staging_version=record.staging_version,
            content_sha256=record.content_sha256,
        )
        return cls(
            document_id=record.document_id,
            tenant_id=record.tenant_id,
            owner_id=record.owner_id,
            lifecycle_state=record.state,
            lifecycle_version=record.version,
            staging_key=record.staging_key,
            staging_version=record.staging_version,
            content_sha256=record.content_sha256,
            filename=record.filename,
            content_type=record.content_type,
            size_bytes=record.size_bytes,
            uploaded_at=record.uploaded_at,
            operation_id=record.ingestion_operation_id or operation_id,
            client_token=record.ingestion_client_token or client_token,
            attempt_count=record.ingestion_attempt_count,
            next_attempt_at=record.ingestion_next_attempt_at or next_attempt_at,
            lease_owner=record.ingestion_lease_owner,
            lease_expires_at=record.ingestion_lease_expires_at,
            immutable_source_key=record.immutable_source_key,
            immutable_source_version=record.immutable_source_version,
            immutable_source_sha256=record.immutable_source_sha256,
            immutable_metadata_key=record.immutable_metadata_key,
            immutable_metadata_version=record.immutable_metadata_version,
            immutable_metadata_sha256=record.immutable_metadata_sha256,
            submission_started_at=record.ingestion_submission_started_at,
            indexing_deadline_at=record.ingestion_indexing_deadline_at,
        )

    @property
    def has_complete_immutable_source(self) -> bool:
        fields = (
            self.immutable_source_key,
            self.immutable_source_version,
            self.immutable_source_sha256,
            self.immutable_metadata_key,
            self.immutable_metadata_version,
            self.immutable_metadata_sha256,
        )
        expected_key = (
            f"novamind-documents/tenants/{self.tenant_id}/owners/{self.owner_id}/"
            f"documents/{self.document_id}/immutable/{self.operation_id}/"
            f"{self.content_sha256}/{self.filename}"
        )
        return (
            all(isinstance(value, str) and value for value in fields)
            and self.immutable_source_key == expected_key
            and self.immutable_metadata_key == f"{expected_key}.metadata.json"
            and self.immutable_source_sha256 == self.content_sha256
        )


def _is_sortable_utc_timestamp(value: str) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError:
        return False
    return (
        parsed.tzinfo is not None
        and parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z") == value
    )
