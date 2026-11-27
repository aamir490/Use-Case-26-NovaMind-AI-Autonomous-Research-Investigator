"""Critical security tests for D2 document upload pipeline.

Covers:
- Tenant/owner isolation in staging storage and upload repository.
- Duplicate/concurrent upload protection via conditional writes.
- S3 checksum, encryption and version verification paths.
- Incorrect lifecycle state (INGESTION_FAILED) no longer returns SUCCESS.
- Sensitive data not exposed in validation error messages.
- UUID validation does not propagate internal ValueError detail.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from config import Settings
from ingestion.document_repository import DocumentRepository, tenant_owner_key
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.models import DocumentFormat, IngestionStatus, ValidatedDocument
from ingestion.staging_storage import S3StagingStorage, StagingStorageError
from ingestion.upload_repository import UploadConflictError, UploadRepository
from ingestion.upload_service import SecureDocumentUploadService
from rag.models import TrustedAccessContext

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

TENANT = "novamind-test-tenant"
OWNER = "owner-aaaa-0001"
ACCOUNT = "357001292388"
BUCKET = "test-bucket"


def _context(*, tenant: str = TENANT, owner: str = OWNER) -> TrustedAccessContext:
    return TrustedAccessContext(tenant_id=tenant, principal_id=owner, owner_id=owner)


def _doc_id() -> str:
    return str(uuid4())


def _record(
    document_id: str,
    *,
    state: DocumentLifecycleState = DocumentLifecycleState.CREATED,
    tenant: str = TENANT,
    owner: str = OWNER,
    version: int = 1,
) -> DocumentLifecycleRecord:
    return DocumentLifecycleRecord(
        document_id=document_id,
        tenant_id=tenant,
        owner_id=owner,
        state=state,
        version=version,
    )


def _validated(document_id: str, content: bytes = b"%PDF-1.7 body") -> ValidatedDocument:
    return ValidatedDocument(
        document_id=document_id,
        normalized_filename="report.pdf",
        content=content,
        content_type="application/pdf",
        document_format=DocumentFormat.PDF,
        size_bytes=len(content),
    )


# ---------------------------------------------------------------------------
# 1. Staging storage: integrity errors propagate, not swallowed
# ---------------------------------------------------------------------------

class _FakeS3Client:
    def __init__(self, *, put_response: dict | None = None, head_response: dict | None = None,
                 put_raises: Exception | None = None, head_raises: Exception | None = None) -> None:
        self._put_response = put_response
        self._head_response = head_response
        self._put_raises = put_raises
        self._head_raises = head_raises

    def put_object(self, **kwargs: Any) -> dict:
        if self._put_raises:
            raise self._put_raises
        return self._put_response or {}

    def head_object(self, **kwargs: Any) -> dict:
        if self._head_raises:
            raise self._head_raises
        return self._head_response or {}


def _good_put(checksum_b64: str, version: str = "v1") -> dict:
    return {
        "ResponseMetadata": {"HTTPStatusCode": 200},
        "VersionId": version,
        "ChecksumSHA256": checksum_b64,
    }


def _good_head(checksum_b64: str, version: str = "v1", size: int = 13,
               content_type: str = "application/pdf") -> dict:
    return {
        "ResponseMetadata": {"HTTPStatusCode": 200},
        "VersionId": version,
        "ContentLength": size,
        "ContentType": content_type,
        "ChecksumSHA256": checksum_b64,
        "ServerSideEncryption": "AES256",
        "DeleteMarker": False,
    }


def _checksum_b64(content: bytes) -> str:
    import base64
    import hashlib
    return base64.b64encode(hashlib.sha256(content).digest()).decode("ascii")


def test_staging_put_aws_error_raises_staging_error() -> None:
    """AWS put_object failure must raise StagingStorageError, not propagate boto3 error."""
    content = b"%PDF-1.7 body"
    client = _FakeS3Client(put_raises=RuntimeError("connection reset"))
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id)
    ctx = _context()
    with pytest.raises(StagingStorageError):
        storage.store(document=doc, context=ctx, record=rec)


def test_staging_missing_version_id_raises_staging_error() -> None:
    """put_object response without VersionId must raise StagingStorageError."""
    content = b"%PDF-1.7 body"
    b64 = _checksum_b64(content)
    put_resp = {"ResponseMetadata": {"HTTPStatusCode": 200}, "ChecksumSHA256": b64}
    client = _FakeS3Client(put_response=put_resp)
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id)
    ctx = _context()
    with pytest.raises(StagingStorageError) as exc_info:
        storage.store(document=doc, context=ctx, record=rec)
    # Must NOT be the generic outer message; must be the integrity-specific message
    assert "confirmed" in str(exc_info.value).lower()


def test_staging_checksum_mismatch_in_head_raises_integrity_error() -> None:
    """head_object returning wrong checksum must raise StagingStorageError with integrity message."""
    content = b"%PDF-1.7 body"
    b64 = _checksum_b64(content)
    put_resp = _good_put(b64, version="v-abc")
    # Return a different checksum in head
    head_resp = _good_head("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", version="v-abc",
                            size=len(content))
    client = _FakeS3Client(put_response=put_resp, head_response=head_resp)
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id)
    ctx = _context()
    with pytest.raises(StagingStorageError) as exc_info:
        storage.store(document=doc, context=ctx, record=rec)
    assert "integrity" in str(exc_info.value).lower()


def test_staging_missing_sse_in_head_raises_integrity_error() -> None:
    """head_object without AES256 SSE must raise StagingStorageError with integrity message."""
    content = b"%PDF-1.7 body"
    b64 = _checksum_b64(content)
    put_resp = _good_put(b64, version="v-abc")
    head_resp = _good_head(b64, version="v-abc", size=len(content))
    head_resp["ServerSideEncryption"] = "NONE"
    client = _FakeS3Client(put_response=put_resp, head_response=head_resp)
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id)
    ctx = _context()
    with pytest.raises(StagingStorageError) as exc_info:
        storage.store(document=doc, context=ctx, record=rec)
    assert "integrity" in str(exc_info.value).lower()


def test_staging_cross_tenant_record_rejected() -> None:
    """Record with wrong tenant must be rejected before any S3 call."""
    content = b"%PDF-1.7 body"
    client = _FakeS3Client()
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    # Record has a different tenant than the context
    rec = _record(doc_id, tenant="other-tenant")
    ctx = _context()
    with pytest.raises((ValueError, StagingStorageError)):
        storage.store(document=doc, context=ctx, record=rec)


def test_staging_cross_owner_record_rejected() -> None:
    """Record with wrong owner must be rejected before any S3 call."""
    content = b"%PDF-1.7 body"
    client = _FakeS3Client()
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id, owner="other-owner")
    ctx = _context()
    with pytest.raises((ValueError, StagingStorageError)):
        storage.store(document=doc, context=ctx, record=rec)


def test_staging_non_created_state_rejected() -> None:
    """Record not in CREATED state must be rejected."""
    content = b"%PDF-1.7 body"
    client = _FakeS3Client()
    storage = S3StagingStorage(client=client, bucket_name=BUCKET, account_id=ACCOUNT)
    doc_id = _doc_id()
    doc = _validated(doc_id, content)
    rec = _record(doc_id, state=DocumentLifecycleState.UPLOAD_ACCEPTED, version=2)
    ctx = _context()
    with pytest.raises((ValueError, StagingStorageError)):
        storage.store(document=doc, context=ctx, record=rec)


# ---------------------------------------------------------------------------
# 2. INGESTION_FAILED state must not return IngestionStatus.SUCCESS
# ---------------------------------------------------------------------------

def test_existing_ingestion_failed_returns_error_not_success() -> None:
    """find_existing returning INGESTION_FAILED must map to STORAGE_ERROR, not SUCCESS."""
    doc_id = _doc_id()
    ctx = _context()
    content = b"%PDF-1.7 body"

    mock_repo = MagicMock()
    mock_storage = MagicMock()

    failed_record = _record(doc_id, state=DocumentLifecycleState.INGESTION_FAILED, version=4)
    mock_repo.find_existing.return_value = failed_record

    svc = SecureDocumentUploadService(
        repository=mock_repo,
        storage=mock_storage,
        settings=Settings(ingestion_enabled=True),
    )

    request_id = str(uuid4())
    result = svc.ingest(
        filename="report.pdf",
        content=content,
        access_context=ctx,
        declared_content_type="application/pdf",
        request_id=request_id,
    )

    assert result.status is not IngestionStatus.SUCCESS
    assert result.status is IngestionStatus.STORAGE_ERROR
    assert result.error is not None
    assert result.error.code == "ingestion_failed"
    # Confirm storage was never called
    mock_storage.store.assert_not_called()


def test_existing_authorized_state_returns_success() -> None:
    """find_existing returning AUTHORIZED must still return IngestionStatus.SUCCESS."""
    doc_id = _doc_id()
    ctx = _context()

    mock_repo = MagicMock()
    mock_storage = MagicMock()

    auth_record = _record(doc_id, state=DocumentLifecycleState.AUTHORIZED, version=5)
    mock_repo.find_existing.return_value = auth_record

    svc = SecureDocumentUploadService(
        repository=mock_repo,
        storage=mock_storage,
        settings=Settings(ingestion_enabled=True),
    )

    result = svc.ingest(
        filename="report.pdf",
        content=b"%PDF-1.7 body",
        access_context=ctx,
        declared_content_type="application/pdf",
        request_id=str(uuid4()),
    )

    assert result.status is IngestionStatus.SUCCESS
    mock_storage.store.assert_not_called()


# ---------------------------------------------------------------------------
# 3. DynamoDB conditional write: conflict on duplicate document_id
# ---------------------------------------------------------------------------

def test_reserve_raises_on_duplicate_document_id() -> None:
    """put_item raising (simulating ConditionalCheckFailed) must propagate as UploadRepositoryError."""
    from ingestion.upload_repository import UploadRepositoryError

    doc_id = _doc_id()
    ctx = _context()
    doc = _validated(doc_id)

    mock_client = MagicMock()
    mock_client.put_item.side_effect = Exception("ConditionalCheckFailedException")
    repo = UploadRepository(client=mock_client, table_name="test-table")

    with pytest.raises(UploadRepositoryError):
        repo.reserve(document=doc, context=ctx)

    # Verify ConditionExpression was present in the call
    call_kwargs = mock_client.put_item.call_args.kwargs
    assert "attribute_not_exists(document_id)" in call_kwargs.get("ConditionExpression", "")


def test_find_existing_cross_tenant_raises_conflict() -> None:
    """find_existing with wrong tenant_id on existing record must raise UploadConflictError."""

    doc_id = _doc_id()
    ctx = _context()
    attacker_ctx = _context(tenant="attacker-tenant")
    doc = _validated(doc_id)

    # Simulate DynamoDB returning a record owned by TENANT, not attacker
    item = {
        "document_id": {"S": doc_id},
        "tenant_id": {"S": TENANT},
        "owner_id": {"S": OWNER},
        "tenant_owner_key": {"S": tenant_owner_key(ctx)},
        "state": {"S": "created"},
        "version": {"N": "1"},
        "filename": {"S": doc.normalized_filename},
        "content_type": {"S": doc.content_type},
        "size_bytes": {"N": str(doc.size_bytes)},
        "content_sha256": {"S": "a" * 64},
        "source_deleted": {"BOOL": False},
        "metadata_deleted": {"BOOL": False},
        "vectors_synchronized": {"BOOL": False},
        "retrieval_absence_confirmed": {"BOOL": False},
    }
    mock_client = MagicMock()
    mock_client.get_item.return_value = {"Item": item}
    repo = UploadRepository(client=mock_client, table_name="test-table")

    with pytest.raises(UploadConflictError):
        repo.find_existing(document=doc, context=attacker_ctx)


def test_confirm_upload_condition_includes_tenant_and_owner() -> None:
    """confirm_upload ConditionExpression must bind tenant_id and owner_id."""

    doc_id = _doc_id()
    ctx = _context()
    rec = _record(doc_id)

    mock_client = MagicMock()
    mock_client.update_item.return_value = {}
    repo = UploadRepository(client=mock_client, table_name="test-table")

    import hashlib
    checksum = hashlib.sha256(b"content").hexdigest()
    staging_key = (
        f"novamind-staging/tenants/{TENANT}/owners/{OWNER}"
        f"/documents/{doc_id}/report.pdf"
    )

    repo.confirm_upload(
        record=rec,
        context=ctx,
        staging_key=staging_key,
        staging_version="v-xyz",
        content_sha256=checksum,
    )

    call_kwargs = mock_client.update_item.call_args.kwargs
    cond = call_kwargs.get("ConditionExpression", "")
    assert "tenant_id" in cond
    assert "owner_id" in cond
    assert "tenant_owner_key" in cond
    assert "content_sha256" in cond
    assert "attribute_not_exists(staging_key)" in cond


# ---------------------------------------------------------------------------
# 4. Document repository: invalid UUIDs do not expose internal ValueError
# ---------------------------------------------------------------------------

def test_get_document_status_invalid_uuid_raises_clean_value_error() -> None:
    """Non-UUID document_id must raise ValueError without propagating UUID() detail."""
    mock_client = MagicMock()
    repo = DocumentRepository(client=mock_client, table_name="test-table")
    ctx = _context()

    with pytest.raises(ValueError) as exc_info:
        repo.get_document_status(context=ctx, document_id="not-a-uuid-at-all")

    # Message must be generic, not expose Python UUID parsing internals
    assert "invalid document identifier" in str(exc_info.value).lower()
    mock_client.get_item.assert_not_called()


def test_list_documents_invalid_cursor_raises_clean_value_error() -> None:
    """Non-UUID cursor must raise ValueError without propagating UUID() detail."""
    mock_client = MagicMock()
    mock_client.query.return_value = {"Items": []}
    repo = DocumentRepository(client=mock_client, table_name="test-table")
    ctx = _context()

    with pytest.raises(ValueError) as exc_info:
        repo.list_documents(context=ctx, cursor="../../etc/passwd")

    assert "invalid" in str(exc_info.value).lower()


def test_get_document_status_cross_tenant_returns_none() -> None:
    """get_document_status must return None when record tenant_id differs from context."""
    doc_id = _doc_id()
    ctx = _context()

    item = {
        "document_id": {"S": doc_id},
        "tenant_id": {"S": "other-tenant"},
        "owner_id": {"S": OWNER},
        "tenant_owner_key": {"S": tenant_owner_key(_context(tenant="other-tenant"))},
        "state": {"S": "authorized"},
        "version": {"N": "5"},
        "source_deleted": {"BOOL": False},
        "metadata_deleted": {"BOOL": False},
        "vectors_synchronized": {"BOOL": False},
        "retrieval_absence_confirmed": {"BOOL": False},
    }
    mock_client = MagicMock()
    mock_client.get_item.return_value = {"Item": item}
    repo = DocumentRepository(client=mock_client, table_name="test-table")

    result = repo.get_document_status(context=ctx, document_id=doc_id)
    assert result is None


def test_get_document_status_mismatched_owner_key_returns_none() -> None:
    """get_document_status must return None when tenant_owner_key doesn't match context."""
    doc_id = _doc_id()
    ctx = _context()
    # Record has correct tenant/owner but wrong composite key
    item = {
        "document_id": {"S": doc_id},
        "tenant_id": {"S": TENANT},
        "owner_id": {"S": OWNER},
        "tenant_owner_key": {"S": '["other-tenant","other-owner"]'},
        "state": {"S": "authorized"},
        "version": {"N": "5"},
        "source_deleted": {"BOOL": False},
        "metadata_deleted": {"BOOL": False},
        "vectors_synchronized": {"BOOL": False},
        "retrieval_absence_confirmed": {"BOOL": False},
    }
    mock_client = MagicMock()
    mock_client.get_item.return_value = {"Item": item}
    repo = DocumentRepository(client=mock_client, table_name="test-table")

    result = repo.get_document_status(context=ctx, document_id=doc_id)
    assert result is None


# ---------------------------------------------------------------------------
# 5. Upload service: validation errors never expose filename/content detail
# ---------------------------------------------------------------------------

def test_upload_service_validation_error_message_is_generic() -> None:
    """Validation failure response must not echo back filename or content bytes."""
    mock_repo = MagicMock()
    mock_storage = MagicMock()
    svc = SecureDocumentUploadService(
        repository=mock_repo,
        storage=mock_storage,
        settings=Settings(ingestion_enabled=True),
    )
    ctx = _context()

    result = svc.ingest(
        filename="../../etc/passwd",
        content=b"some content",
        access_context=ctx,
        request_id=str(uuid4()),
    )

    assert result.status is IngestionStatus.VALIDATION_ERROR
    assert result.error is not None
    # Error message must not echo back the malicious filename
    assert "etc/passwd" not in (result.error.message or "")
    assert "etc/passwd" not in (result.error.code or "")
    mock_repo.find_existing.assert_not_called()
    mock_storage.store.assert_not_called()


def test_upload_service_no_access_context_returns_authorization_error() -> None:
    """No access context must return AUTHORIZATION_ERROR without calling any service."""
    mock_repo = MagicMock()
    mock_storage = MagicMock()
    svc = SecureDocumentUploadService(
        repository=mock_repo,
        storage=mock_storage,
        settings=Settings(ingestion_enabled=True),
    )

    result = svc.ingest(
        filename="report.pdf",
        content=b"%PDF-1.7 body",
        access_context=None,
        request_id=str(uuid4()),
    )

    assert result.status is IngestionStatus.AUTHORIZATION_ERROR
    mock_repo.reserve.assert_not_called()
    mock_storage.store.assert_not_called()
