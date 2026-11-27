"""Pure, offline document-lifecycle and retrieval-authorization contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from auth.models import AuthenticatedUser, Permission
from rag.models import TrustedAccessContext


class DocumentLifecycleState(StrEnum):
    CREATED = "created"
    UPLOAD_ACCEPTED = "upload_accepted"
    INGESTION_PENDING = "ingestion_pending"
    INDEXING = "indexing"
    AUTHORIZED = "authorized"
    INGESTION_FAILED = "ingestion_failed"
    REVOKED = "revoked"
    DELETION_PENDING = "deletion_pending"
    DELETED = "deleted"


class CleanupAction(StrEnum):
    DELETE_SOURCE_OBJECT = "delete_source_object"
    DELETE_METADATA_OBJECT = "delete_metadata_object"
    SYNCHRONIZE_VECTORS = "synchronize_vectors"
    VERIFY_RETRIEVAL_ABSENCE = "verify_retrieval_absence"
    CONFIRM_DELETION = "confirm_deletion"


class DocumentLifecycleError(ValueError):
    """Base class for sanitized lifecycle failures."""


class IllegalDocumentTransition(DocumentLifecycleError):
    pass


class StaleDocumentVersion(DocumentLifecycleError):
    pass


class DocumentAuthorizationError(DocumentLifecycleError):
    pass


class DocumentNotRetrievable(DocumentLifecycleError):
    pass


class CleanupNotConfirmed(DocumentLifecycleError):
    pass


@dataclass(frozen=True, slots=True)
class DocumentLifecycleRecord:
    """Server-authoritative lifecycle metadata with unverified cleanup claims."""

    document_id: str
    tenant_id: str
    owner_id: str
    state: DocumentLifecycleState
    version: int
    source_deleted: bool = False
    metadata_deleted: bool = False
    vectors_synchronized: bool = False
    retrieval_absence_confirmed: bool = False
    filename: str | None = None
    content_type: str | None = None
    size_bytes: int | None = None
    uploaded_at: str | None = None
    staging_key: str | None = None
    staging_version: str | None = None
    content_sha256: str | None = None
    immutable_source_key: str | None = None
    immutable_source_version: str | None = None
    immutable_source_sha256: str | None = None
    immutable_metadata_key: str | None = None
    immutable_metadata_version: str | None = None
    immutable_metadata_sha256: str | None = None
    ingestion_operation_id: str | None = None
    ingestion_client_token: str | None = None
    ingestion_lease_owner: str | None = None
    ingestion_lease_expires_at: str | None = None
    ingestion_attempt_count: int = 0
    ingestion_next_attempt_at: str | None = None
    ingestion_submission_started_at: str | None = None
    ingestion_indexing_deadline_at: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.document_id, str)
            or not self.document_id.strip()
            or not isinstance(self.tenant_id, str)
            or not self.tenant_id.strip()
            or not isinstance(self.owner_id, str)
            or not self.owner_id.strip()
            or not isinstance(self.state, DocumentLifecycleState)
            or type(self.version) is not int
            or self.version < 1
            or type(self.ingestion_attempt_count) is not int
            or self.ingestion_attempt_count < 0
            or any(
                type(value) is not bool
                for value in (
                    self.source_deleted,
                    self.metadata_deleted,
                    self.vectors_synchronized,
                    self.retrieval_absence_confirmed,
                )
            )
        ):
            raise DocumentLifecycleError("Document lifecycle record is invalid.")
        self._validate_optional_storage_evidence()
        self._validate_optional_work_evidence()
        self._validate_optional_document_evidence()
        if self.retrieval_absence_confirmed and not self.vectors_synchronized:
            raise DocumentLifecycleError(
                "Retrieval absence cannot be confirmed before vector synchronization."
            )
        cleanup_confirmed = (
            self.source_deleted
            and self.metadata_deleted
            and self.vectors_synchronized
            and self.retrieval_absence_confirmed
        )
        if self.state is DocumentLifecycleState.DELETED and not cleanup_confirmed:
            raise DocumentLifecycleError("Deleted document cleanup is not confirmed.")
        cleanup_started = any(
            (
                self.source_deleted,
                self.metadata_deleted,
                self.vectors_synchronized,
                self.retrieval_absence_confirmed,
            )
        )
        if cleanup_started and self.state not in {
            DocumentLifecycleState.DELETION_PENDING,
            DocumentLifecycleState.DELETED,
        }:
            raise DocumentLifecycleError("Cleanup state is inconsistent.")

    def _validate_optional_storage_evidence(self) -> None:
        staging_fields = (self.staging_key, self.staging_version, self.content_sha256)
        for fields in (
            (
                self.immutable_source_key,
                self.immutable_source_version,
                self.immutable_source_sha256,
                self.immutable_metadata_key,
                self.immutable_metadata_version,
                self.immutable_metadata_sha256,
            ),
        ):
            if any(value is not None and (not isinstance(value, str) or not value) for value in fields):
                raise DocumentLifecycleError("Document storage evidence is invalid.")
            if any(value is not None for value in fields) and any(value is None for value in fields):
                raise DocumentLifecycleError("Document storage evidence is incomplete.")
        if any(value is not None and (not isinstance(value, str) or not value) for value in staging_fields):
            raise DocumentLifecycleError("Document storage evidence is invalid.")
        created_checksum_only = (
            self.state is DocumentLifecycleState.CREATED
            and self.content_sha256 is not None
            and self.staging_key is None
            and self.staging_version is None
        )
        if (
            not created_checksum_only
            and any(value is not None for value in staging_fields)
            and any(value is None for value in staging_fields)
        ):
            raise DocumentLifecycleError("Document storage evidence is incomplete.")
        for checksum in (
            self.content_sha256,
            self.immutable_source_sha256,
            self.immutable_metadata_sha256,
        ):
            if checksum is not None and (
                len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum)
            ):
                raise DocumentLifecycleError("Document storage checksum is invalid.")

    def _validate_optional_work_evidence(self) -> None:
        for fields in (
            (self.ingestion_operation_id, self.ingestion_client_token),
            (self.ingestion_lease_owner, self.ingestion_lease_expires_at),
            (self.ingestion_submission_started_at, self.ingestion_indexing_deadline_at),
        ):
            if any(value is not None and (not isinstance(value, str) or not value) for value in fields):
                raise DocumentLifecycleError("Document ingestion work evidence is invalid.")
            if any(value is not None for value in fields) and any(value is None for value in fields):
                raise DocumentLifecycleError("Document ingestion work evidence is incomplete.")
        if self.ingestion_next_attempt_at is not None and (
            not isinstance(self.ingestion_next_attempt_at, str) or not self.ingestion_next_attempt_at
        ):
            raise DocumentLifecycleError("Document ingestion retry time is invalid.")

    def _validate_optional_document_evidence(self) -> None:
        document_fields = (self.filename, self.content_type, self.size_bytes)
        if any(value is not None for value in document_fields):
            if (
                not isinstance(self.filename, str)
                or not self.filename
                or not isinstance(self.content_type, str)
                or not self.content_type
                or type(self.size_bytes) is not int
                or self.size_bytes < 1
            ):
                raise DocumentLifecycleError("Document upload evidence is invalid.")
        if self.uploaded_at is not None and (not isinstance(self.uploaded_at, str) or not self.uploaded_at):
            raise DocumentLifecycleError("Document upload timestamp is invalid.")


_ALLOWED_TRANSITIONS: dict[DocumentLifecycleState, frozenset[DocumentLifecycleState]] = {
    DocumentLifecycleState.CREATED: frozenset(
        {DocumentLifecycleState.UPLOAD_ACCEPTED, DocumentLifecycleState.REVOKED}
    ),
    DocumentLifecycleState.UPLOAD_ACCEPTED: frozenset(
        {
            DocumentLifecycleState.INGESTION_PENDING,
            DocumentLifecycleState.INGESTION_FAILED,
            DocumentLifecycleState.REVOKED,
        }
    ),
    DocumentLifecycleState.INGESTION_PENDING: frozenset(
        {
            DocumentLifecycleState.INDEXING,
            DocumentLifecycleState.INGESTION_FAILED,
            DocumentLifecycleState.REVOKED,
        }
    ),
    DocumentLifecycleState.INDEXING: frozenset(
        {
            DocumentLifecycleState.INGESTION_PENDING,
            DocumentLifecycleState.AUTHORIZED,
            DocumentLifecycleState.INGESTION_FAILED,
            DocumentLifecycleState.REVOKED,
        }
    ),
    DocumentLifecycleState.AUTHORIZED: frozenset({DocumentLifecycleState.REVOKED}),
    DocumentLifecycleState.INGESTION_FAILED: frozenset(
        {DocumentLifecycleState.INGESTION_PENDING, DocumentLifecycleState.REVOKED}
    ),
    DocumentLifecycleState.REVOKED: frozenset({DocumentLifecycleState.DELETION_PENDING}),
    DocumentLifecycleState.DELETION_PENDING: frozenset({DocumentLifecycleState.DELETED}),
    DocumentLifecycleState.DELETED: frozenset(),
}


def create_document(
    *,
    access_context: TrustedAccessContext,
    document_id_factory: Callable[[], str],
) -> DocumentLifecycleRecord:
    """Create a record from server-controlled identity and identifier generation."""

    document_id = document_id_factory()
    if not isinstance(document_id, str) or not document_id.strip():
        raise DocumentLifecycleError("Server document identifier is invalid.")
    return DocumentLifecycleRecord(
        document_id=document_id,
        tenant_id=access_context.tenant_id,
        owner_id=access_context.owner_id,
        state=DocumentLifecycleState.CREATED,
        version=1,
    )


def transition_document(
    record: DocumentLifecycleRecord,
    target: DocumentLifecycleState,
    *,
    expected_version: int,
) -> DocumentLifecycleRecord:
    if expected_version != record.version:
        raise StaleDocumentVersion("Document lifecycle version is stale.")
    if target not in _ALLOWED_TRANSITIONS[record.state]:
        raise IllegalDocumentTransition("Document lifecycle transition is not allowed.")
    if target is DocumentLifecycleState.DELETED and not (
        record.source_deleted
        and record.metadata_deleted
        and record.vectors_synchronized
        and record.retrieval_absence_confirmed
    ):
        raise CleanupNotConfirmed("Document cleanup is not confirmed.")
    return replace(record, state=target, version=record.version + 1)


def request_deletion(record: DocumentLifecycleRecord, *, expected_version: int) -> DocumentLifecycleRecord:
    """Idempotently enter cleanup only after authoritative revocation."""

    if expected_version != record.version:
        raise StaleDocumentVersion("Document lifecycle version is stale.")
    if record.state in {DocumentLifecycleState.DELETION_PENDING, DocumentLifecycleState.DELETED}:
        return record
    if record.state is not DocumentLifecycleState.REVOKED:
        raise IllegalDocumentTransition("Document must be revoked before deletion.")
    return transition_document(
        record,
        DocumentLifecycleState.DELETION_PENDING,
        expected_version=expected_version,
    )


def record_cleanup_progress(
    record: DocumentLifecycleRecord,
    *,
    expected_version: int,
    source_deleted: bool = False,
    metadata_deleted: bool = False,
    vectors_synchronized: bool = False,
    retrieval_absence_confirmed: bool = False,
) -> DocumentLifecycleRecord:
    """Record monotonic cleanup claims without claiming deletion completion.

    These flags are domain inputs, not verified AWS operation results. Retrieval
    absence is accepted only after a prior call has recorded vector
    synchronization.
    """

    if expected_version != record.version:
        raise StaleDocumentVersion("Document lifecycle version is stale.")
    if record.state is not DocumentLifecycleState.DELETION_PENDING:
        raise IllegalDocumentTransition("Document cleanup is not pending.")
    if any(
        type(value) is not bool
        for value in (
            source_deleted,
            metadata_deleted,
            vectors_synchronized,
            retrieval_absence_confirmed,
        )
    ):
        raise DocumentLifecycleError("Cleanup confirmation is invalid.")
    if retrieval_absence_confirmed and not record.vectors_synchronized:
        raise CleanupNotConfirmed("Vector synchronization must be confirmed before retrieval absence.")
    updated = replace(
        record,
        source_deleted=record.source_deleted or source_deleted,
        metadata_deleted=record.metadata_deleted or metadata_deleted,
        vectors_synchronized=record.vectors_synchronized or vectors_synchronized,
        retrieval_absence_confirmed=(record.retrieval_absence_confirmed or retrieval_absence_confirmed),
    )
    if updated == record:
        return record
    return replace(updated, version=record.version + 1)


def complete_deletion(record: DocumentLifecycleRecord, *, expected_version: int) -> DocumentLifecycleRecord:
    if expected_version != record.version:
        raise StaleDocumentVersion("Document lifecycle version is stale.")
    if record.state is DocumentLifecycleState.DELETED:
        return record
    if record.state is not DocumentLifecycleState.DELETION_PENDING or not (
        record.source_deleted
        and record.metadata_deleted
        and record.vectors_synchronized
        and record.retrieval_absence_confirmed
    ):
        raise CleanupNotConfirmed("Document cleanup is not confirmed.")
    return transition_document(
        record,
        DocumentLifecycleState.DELETED,
        expected_version=expected_version,
    )


def cleanup_plan(record: DocumentLifecycleRecord) -> tuple[CleanupAction, ...]:
    """Return an idempotent plan; execution belongs to a future durable worker."""

    if record.state is not DocumentLifecycleState.DELETION_PENDING:
        return ()
    actions: list[CleanupAction] = []
    if not record.source_deleted:
        actions.append(CleanupAction.DELETE_SOURCE_OBJECT)
    if not record.metadata_deleted:
        actions.append(CleanupAction.DELETE_METADATA_OBJECT)
    if not record.vectors_synchronized:
        actions.append(CleanupAction.SYNCHRONIZE_VECTORS)
    if not actions and not record.retrieval_absence_confirmed:
        actions.append(CleanupAction.VERIFY_RETRIEVAL_ABSENCE)
    if not actions:
        actions.append(CleanupAction.CONFIRM_DELETION)
    return tuple(actions)


def require_indexing_eligible(
    record: DocumentLifecycleRecord,
    access_context: TrustedAccessContext,
) -> DocumentLifecycleRecord:
    """Require trusted ownership and the pre-authorization indexing state."""

    if (
        not isinstance(record, DocumentLifecycleRecord)
        or not isinstance(access_context, TrustedAccessContext)
        or record.tenant_id != access_context.tenant_id
        or record.owner_id != access_context.owner_id
        or record.state is not DocumentLifecycleState.INDEXING
    ):
        raise DocumentAuthorizationError("Document ingestion access is denied.")
    return record


def require_retrieval_eligible(
    record: DocumentLifecycleRecord,
    user: AuthenticatedUser,
) -> DocumentLifecycleRecord:
    """Authorize retrieval using verified membership plus authoritative state."""

    if not isinstance(user, AuthenticatedUser) or not user.permits(Permission.PRIVATE_RAG):
        raise DocumentAuthorizationError("Document access is denied.")
    context = user.principal.access_context
    if context.tenant_id != record.tenant_id or context.owner_id != record.owner_id:
        raise DocumentAuthorizationError("Document access is denied.")
    if record.state is not DocumentLifecycleState.AUTHORIZED:
        raise DocumentNotRetrievable("Document is not available for retrieval.")
    if record.ingestion_operation_id and not _has_complete_immutable_source(record):
        raise DocumentNotRetrievable("Document is not available for retrieval.")
    return record


def _has_complete_immutable_source(record: DocumentLifecycleRecord) -> bool:
    fields = (
        record.immutable_source_key,
        record.immutable_source_version,
        record.immutable_source_sha256,
        record.immutable_metadata_key,
        record.immutable_metadata_version,
        record.immutable_metadata_sha256,
    )
    if not (
        record.filename
        and record.content_sha256
        and record.ingestion_operation_id
        and all(isinstance(value, str) and value for value in fields)
    ):
        return False
    expected_key = (
        f"novamind-documents/tenants/{record.tenant_id}/owners/{record.owner_id}/"
        f"documents/{record.document_id}/immutable/{record.ingestion_operation_id}/"
        f"{record.content_sha256}/{record.filename}"
    )
    return (
        record.immutable_source_key == expected_key
        and record.immutable_metadata_key == f"{expected_key}.metadata.json"
        and record.immutable_source_sha256 == record.content_sha256
    )
