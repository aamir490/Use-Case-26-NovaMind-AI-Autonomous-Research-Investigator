"""Offline security tests for the authoritative document lifecycle contract."""

from __future__ import annotations

from pathlib import Path

import pytest

from auth.models import AuthenticatedUser, Role, TenantMembership, VerifiedIdentity
from ingestion.lifecycle import (
    CleanupAction,
    CleanupNotConfirmed,
    DocumentAuthorizationError,
    DocumentLifecycleError,
    DocumentLifecycleRecord,
    DocumentLifecycleState,
    DocumentNotRetrievable,
    IllegalDocumentTransition,
    StaleDocumentVersion,
    cleanup_plan,
    complete_deletion,
    create_document,
    record_cleanup_progress,
    request_deletion,
    require_retrieval_eligible,
    transition_document,
)
from rag.agentic import VerifiedPrincipal
from rag.models import TrustedAccessContext

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"


def _context(*, tenant_id: str = "tenant-a", owner_id: str = "owner-a") -> TrustedAccessContext:
    return TrustedAccessContext(
        tenant_id=tenant_id,
        owner_id=owner_id,
        principal_id="subject-a",
    )


def _user(
    *,
    tenant_id: str = "tenant-a",
    owner_id: str = "owner-a",
    roles: frozenset[Role] = frozenset({Role.USER}),
) -> AuthenticatedUser:
    context = _context(tenant_id=tenant_id, owner_id=owner_id)
    return AuthenticatedUser(
        identity=VerifiedIdentity(
            subject="subject-a",
            issuer=ISSUER,
            client_id="test-client",
            roles=roles,
        ),
        principal=VerifiedPrincipal(
            access_context=context,
            issuer=ISSUER,
            authenticated=True,
        ),
        membership=TenantMembership(
            tenant_id=tenant_id,
            owner_id=owner_id,
            subject="subject-a",
            issuer=ISSUER,
            tenant_scopes=frozenset({tenant_id}),
        ),
    )


def _record(state: DocumentLifecycleState, *, version: int = 1) -> DocumentLifecycleRecord:
    cleanup_confirmed = state is DocumentLifecycleState.DELETED
    return DocumentLifecycleRecord(
        document_id="document-1",
        tenant_id="tenant-a",
        owner_id="owner-a",
        state=state,
        version=version,
        source_deleted=cleanup_confirmed,
        metadata_deleted=cleanup_confirmed,
        vectors_synchronized=cleanup_confirmed,
        retrieval_absence_confirmed=cleanup_confirmed,
    )


def test_document_creation_uses_server_identity_and_identifier_factory() -> None:
    record = create_document(
        access_context=_context(),
        document_id_factory=lambda: "server-document-1",
    )

    assert record.document_id == "server-document-1"
    assert record.tenant_id == "tenant-a"
    assert record.owner_id == "owner-a"
    assert record.state is DocumentLifecycleState.CREATED
    assert record.version == 1


def test_valid_ingestion_lifecycle_reaches_authorized_state() -> None:
    record = _record(DocumentLifecycleState.CREATED)

    for state in (
        DocumentLifecycleState.UPLOAD_ACCEPTED,
        DocumentLifecycleState.INGESTION_PENDING,
        DocumentLifecycleState.INDEXING,
        DocumentLifecycleState.AUTHORIZED,
    ):
        record = transition_document(record, state, expected_version=record.version)

    assert record.state is DocumentLifecycleState.AUTHORIZED
    assert record.version == 5


def test_illegal_and_stale_transitions_are_rejected() -> None:
    record = _record(DocumentLifecycleState.CREATED, version=3)

    with pytest.raises(IllegalDocumentTransition):
        transition_document(
            record,
            DocumentLifecycleState.AUTHORIZED,
            expected_version=record.version,
        )
    with pytest.raises(StaleDocumentVersion):
        transition_document(
            record,
            DocumentLifecycleState.UPLOAD_ACCEPTED,
            expected_version=2,
        )


def test_only_authorized_owned_document_is_retrievable() -> None:
    record = _record(DocumentLifecycleState.AUTHORIZED)

    assert require_retrieval_eligible(record, _user()) is record


@pytest.mark.parametrize(
    "state",
    [
        DocumentLifecycleState.CREATED,
        DocumentLifecycleState.UPLOAD_ACCEPTED,
        DocumentLifecycleState.INGESTION_PENDING,
        DocumentLifecycleState.INDEXING,
        DocumentLifecycleState.INGESTION_FAILED,
        DocumentLifecycleState.REVOKED,
        DocumentLifecycleState.DELETION_PENDING,
        DocumentLifecycleState.DELETED,
    ],
)
def test_non_authorized_states_are_not_retrievable(state: DocumentLifecycleState) -> None:
    with pytest.raises(DocumentNotRetrievable):
        require_retrieval_eligible(_record(state), _user())


@pytest.mark.parametrize(
    "user",
    [
        _user(tenant_id="tenant-b"),
        _user(owner_id="owner-b"),
        _user(tenant_id="tenant-b", roles=frozenset({Role.ADMIN})),
        _user(roles=frozenset()),
    ],
)
def test_cross_tenant_owner_and_role_escalation_are_denied(user: AuthenticatedUser) -> None:
    with pytest.raises(DocumentAuthorizationError):
        require_retrieval_eligible(_record(DocumentLifecycleState.AUTHORIZED), user)


def test_revocation_is_irreversible_and_precedes_deletion() -> None:
    revoked = transition_document(
        _record(DocumentLifecycleState.AUTHORIZED),
        DocumentLifecycleState.REVOKED,
        expected_version=1,
    )

    with pytest.raises(IllegalDocumentTransition):
        transition_document(
            revoked,
            DocumentLifecycleState.AUTHORIZED,
            expected_version=revoked.version,
        )
    pending = request_deletion(revoked, expected_version=revoked.version)
    assert pending.state is DocumentLifecycleState.DELETION_PENDING


def test_duplicate_deletion_request_is_idempotent() -> None:
    pending = _record(DocumentLifecycleState.DELETION_PENDING, version=4)

    assert request_deletion(pending, expected_version=4) is pending


def test_cleanup_progress_is_monotonic_and_retryable() -> None:
    pending = _record(DocumentLifecycleState.DELETION_PENDING, version=4)
    source_removed = record_cleanup_progress(
        pending,
        expected_version=4,
        source_deleted=True,
    )
    repeated = record_cleanup_progress(
        source_removed,
        expected_version=source_removed.version,
        source_deleted=True,
    )

    assert source_removed.source_deleted is True
    assert repeated is source_removed
    assert cleanup_plan(source_removed) == (
        CleanupAction.DELETE_METADATA_OBJECT,
        CleanupAction.SYNCHRONIZE_VECTORS,
    )


def test_cleanup_progress_rejects_stale_version() -> None:
    with pytest.raises(StaleDocumentVersion):
        record_cleanup_progress(
            _record(DocumentLifecycleState.DELETION_PENDING, version=4),
            expected_version=3,
            source_deleted=True,
        )


def test_retrieval_absence_is_planned_only_after_prior_cleanup() -> None:
    pending = _record(DocumentLifecycleState.DELETION_PENDING)
    assert cleanup_plan(pending) == (
        CleanupAction.DELETE_SOURCE_OBJECT,
        CleanupAction.DELETE_METADATA_OBJECT,
        CleanupAction.SYNCHRONIZE_VECTORS,
    )

    cleaned = record_cleanup_progress(
        pending,
        expected_version=pending.version,
        source_deleted=True,
        metadata_deleted=True,
        vectors_synchronized=True,
    )
    assert cleanup_plan(cleaned) == (CleanupAction.VERIFY_RETRIEVAL_ABSENCE,)

    verified = record_cleanup_progress(
        cleaned,
        expected_version=cleaned.version,
        retrieval_absence_confirmed=True,
    )
    assert cleanup_plan(verified) == (CleanupAction.CONFIRM_DELETION,)


def test_retrieval_absence_confirmation_requires_prior_vector_synchronization() -> None:
    pending = _record(DocumentLifecycleState.DELETION_PENDING)

    with pytest.raises(CleanupNotConfirmed):
        record_cleanup_progress(
            pending,
            expected_version=pending.version,
            retrieval_absence_confirmed=True,
        )
    with pytest.raises(CleanupNotConfirmed):
        record_cleanup_progress(
            pending,
            expected_version=pending.version,
            vectors_synchronized=True,
            retrieval_absence_confirmed=True,
        )


def test_malformed_retrieval_absence_confirmation_is_rejected() -> None:
    with pytest.raises(DocumentLifecycleError):
        record_cleanup_progress(
            _record(DocumentLifecycleState.DELETION_PENDING),
            expected_version=1,
            retrieval_absence_confirmed="confirmed",  # type: ignore[arg-type]
        )
    with pytest.raises(DocumentLifecycleError):
        DocumentLifecycleRecord(
            document_id="document-1",
            tenant_id="tenant-a",
            owner_id="owner-a",
            state=DocumentLifecycleState.DELETION_PENDING,
            version=1,
            retrieval_absence_confirmed="confirmed",  # type: ignore[arg-type]
        )


def test_cleanup_confirmations_remain_monotonic() -> None:
    pending = _record(DocumentLifecycleState.DELETION_PENDING)
    cleaned = record_cleanup_progress(
        pending,
        expected_version=pending.version,
        source_deleted=True,
        metadata_deleted=True,
        vectors_synchronized=True,
    )
    verified = record_cleanup_progress(
        cleaned,
        expected_version=cleaned.version,
        retrieval_absence_confirmed=True,
    )
    repeated = record_cleanup_progress(
        verified,
        expected_version=verified.version,
        source_deleted=False,
        metadata_deleted=False,
        vectors_synchronized=False,
        retrieval_absence_confirmed=False,
    )

    assert verified.source_deleted is True
    assert verified.metadata_deleted is True
    assert verified.vectors_synchronized is True
    assert verified.retrieval_absence_confirmed is True
    assert repeated is verified


def test_deletion_is_not_complete_before_all_cleanup_is_confirmed() -> None:
    pending = record_cleanup_progress(
        _record(DocumentLifecycleState.DELETION_PENDING),
        expected_version=1,
        source_deleted=True,
        metadata_deleted=True,
    )

    with pytest.raises(CleanupNotConfirmed):
        complete_deletion(pending, expected_version=pending.version)


def test_deletion_is_not_complete_with_only_three_cleanup_confirmations() -> None:
    pending = record_cleanup_progress(
        _record(DocumentLifecycleState.DELETION_PENDING),
        expected_version=1,
        source_deleted=True,
        metadata_deleted=True,
        vectors_synchronized=True,
    )

    assert pending.retrieval_absence_confirmed is False
    with pytest.raises(CleanupNotConfirmed):
        complete_deletion(pending, expected_version=pending.version)
    with pytest.raises(DocumentLifecycleError):
        DocumentLifecycleRecord(
            document_id="document-1",
            tenant_id="tenant-a",
            owner_id="owner-a",
            state=DocumentLifecycleState.DELETED,
            version=1,
            source_deleted=True,
            metadata_deleted=True,
            vectors_synchronized=True,
        )


def test_confirmed_cleanup_can_complete_deletion_once() -> None:
    pending = record_cleanup_progress(
        _record(DocumentLifecycleState.DELETION_PENDING),
        expected_version=1,
        source_deleted=True,
        metadata_deleted=True,
        vectors_synchronized=True,
    )
    pending = record_cleanup_progress(
        pending,
        expected_version=pending.version,
        retrieval_absence_confirmed=True,
    )
    deleted = complete_deletion(pending, expected_version=pending.version)

    assert deleted.state is DocumentLifecycleState.DELETED
    assert complete_deletion(deleted, expected_version=deleted.version) is deleted
    assert cleanup_plan(deleted) == ()


def test_lifecycle_contract_matches_phase4b3_metadata_and_has_no_aws_operations() -> None:
    design = (
        PROJECT_ROOT / "infra" / "cloudformation" / "policies" / "PHASE4B3_KNOWLEDGE_BASE_DESIGN.md"
    ).read_text(encoding="utf-8")
    source = (PROJECT_ROOT / "ingestion" / "lifecycle.py").read_text(encoding="utf-8").lower()

    for field in (
        "tenant_id",
        "owner_id",
        "document_id",
        "authorized",
        "retrieval-absence",
        "sidecar",
        "vector",
    ):
        assert field in design
    for field in ("retrieval_absence_confirmed", "verify_retrieval_absence"):
        assert field in source
    for forbidden in (
        "boto3",
        "delete_object(",
        "start_ingestion_job(",
        "retrieve(",
        "requests.",
        "httpx.",
        "urllib.",
    ):
        assert forbidden not in source


def test_pure_contract_documents_unverified_worker_evidence_boundary() -> None:
    documentation = (
        (PROJECT_ROOT / "docs" / "phase4c1" / "PHASE4C1_DOCUMENT_LIFECYCLE.md")
        .read_text(encoding="utf-8")
        .lower()
    )

    assert "unverified" in documentation
    assert "future trusted worker" in documentation
    assert "does not establish aws ingestion or deletion success" in " ".join(documentation.split())
    assert "browser requests" in documentation
