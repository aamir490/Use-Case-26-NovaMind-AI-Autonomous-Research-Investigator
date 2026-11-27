from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from config import Settings
from ingestion.jobs import BedrockIngestionJobService
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.models import DocumentFormat, IngestionStatus
from ingestion.service import SecureDocumentIngestionService
from ingestion.storage import S3DocumentStorage
from ingestion.validation import DocumentValidationError, DocumentValidator
from rag.models import TrustedAccessContext


class FakeS3Client:
    def __init__(self, fail_document: bool = False) -> None:
        self.fail_document = fail_document
        self.put_requests: list[dict[str, Any]] = []
        self.delete_requests: list[dict[str, Any]] = []

    def put_object(self, **request: Any) -> None:
        self.put_requests.append(request)
        if self.fail_document and not request["Key"].endswith(".metadata.json"):
            raise RuntimeError("s3 detail")

    def delete_object(self, **request: Any) -> None:
        self.delete_requests.append(request)


class FakeBedrockAgentClient:
    def __init__(
        self,
        start_response: dict[str, Any] | None = None,
        status_response: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.start_response = start_response or {"ingestionJob": _job_payload()}
        self.status_response = status_response or {"ingestionJob": _job_payload()}
        self.error = error
        self.start_requests: list[dict[str, Any]] = []
        self.status_requests: list[dict[str, Any]] = []

    def start_ingestion_job(self, **request: Any) -> dict[str, Any]:
        self.start_requests.append(request)
        if self.error is not None:
            raise self.error
        return self.start_response

    def get_ingestion_job(self, **request: Any) -> dict[str, Any]:
        self.status_requests.append(request)
        if self.error is not None:
            raise self.error
        return self.status_response


def _settings(**overrides: Any) -> Settings:
    values = {
        "ingestion_enabled": True,
        "document_bucket": "private-documents",
        "document_prefix": "novamind",
        "knowledge_base_id": "kb-test",
        "knowledge_base_data_source_id": "ds-test",
        "max_document_bytes": 1_000,
        "metadata_max_bytes": 10_000,
    }
    values.update(overrides)
    return Settings(**values)


def _context() -> TrustedAccessContext:
    return TrustedAccessContext(
        tenant_id="tenant-a",
        principal_id="user-a",
        owner_id="user-a",
    )


def _indexing_record(
    document_id: str = "document-1",
    context: TrustedAccessContext | None = None,
) -> DocumentLifecycleRecord:
    owner = context or _context()
    return DocumentLifecycleRecord(
        document_id=document_id,
        tenant_id=owner.tenant_id,
        owner_id=owner.owner_id,
        state=DocumentLifecycleState.INDEXING,
        version=1,
    )


def _docx() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types />")
        archive.writestr("word/document.xml", "<w:document />")
    return output.getvalue()


def _job_payload(status: str = "STARTING") -> dict[str, Any]:
    return {
        "ingestionJobId": "job-1",
        "status": status,
        "statistics": {"numberOfDocumentsScanned": 1},
    }


@pytest.mark.parametrize(
    ("filename", "content", "content_type", "document_format"),
    [
        ("report.pdf", b"%PDF-1.7 content", "application/pdf", DocumentFormat.PDF),
        (
            "report.docx",
            _docx(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            DocumentFormat.DOCX,
        ),
        ("notes.txt", b"plain text", "text/plain", DocumentFormat.TXT),
        ("notes.md", b"# heading", "text/markdown", DocumentFormat.MARKDOWN),
    ],
)
def test_supported_formats_validate(
    filename: str,
    content: bytes,
    content_type: str,
    document_format: DocumentFormat,
) -> None:
    document = DocumentValidator(_settings()).validate(
        filename=filename,
        content=content,
        declared_content_type=content_type,
    )

    assert document.document_format is document_format
    assert document.normalized_filename == filename
    assert document.size_bytes == len(content)


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("script.exe", b"binary"),
        ("empty.txt", b""),
        ("bad.pdf", b"not-pdf"),
        ("bad.docx", b"not-a-zip"),
        ("bad.txt", b"\xff"),
        ("../escape.txt", b"text"),
        ("folder\\escape.txt", b"text"),
    ],
)
def test_invalid_documents_are_rejected(filename: str, content: bytes) -> None:
    with pytest.raises(DocumentValidationError):
        DocumentValidator(_settings()).validate(
            filename=filename,
            content=content,
        )


def test_oversized_document_and_mismatched_content_type_are_rejected() -> None:
    validator = DocumentValidator(_settings(max_document_bytes=5))

    with pytest.raises(DocumentValidationError):
        validator.validate(filename="large.txt", content=b"123456")
    with pytest.raises(DocumentValidationError):
        validator.validate(
            filename="report.pdf",
            content=b"%PDF-1.7",
            declared_content_type="text/plain",
        )


def test_ingestion_is_disabled_by_default_without_storage_calls() -> None:
    client = FakeS3Client()
    service = SecureDocumentIngestionService(
        settings=Settings(),
        storage=S3DocumentStorage(settings=Settings(), client=client),
    )

    result = service.ingest(
        filename="notes.txt",
        content=b"content",
        access_context=_context(),
        lifecycle_record=None,
    )

    assert result.status is IngestionStatus.DISABLED
    assert client.put_requests == []


def test_private_ingestion_requires_trusted_context() -> None:
    client = FakeS3Client()
    settings = _settings()
    service = SecureDocumentIngestionService(
        settings=settings,
        storage=S3DocumentStorage(settings=settings, client=client),
    )

    result = service.ingest(
        filename="notes.txt",
        content=b"content",
        access_context=None,
        lifecycle_record=None,
    )

    assert result.status is IngestionStatus.AUTHORIZATION_ERROR
    assert client.put_requests == []


def test_s3_requests_use_server_controlled_keys_encryption_and_metadata() -> None:
    client = FakeS3Client()
    settings = _settings()
    service = SecureDocumentIngestionService(
        settings=settings,
        storage=S3DocumentStorage(settings=settings, client=client),
    )

    result = service.ingest(
        filename="report.pdf",
        content=b"%PDF-1.7 content",
        access_context=_context(),
        lifecycle_record=_indexing_record(),
    )

    assert result.status is IngestionStatus.SUCCESS
    assert result.document is not None
    assert len(client.put_requests) == 2
    metadata_request, document_request = client.put_requests
    assert metadata_request["Key"].endswith("report.pdf.metadata.json")
    assert document_request["Key"].endswith("report.pdf")
    assert "/tenants/tenant-a/owners/user-a/" in document_request["Key"]
    assert document_request["ServerSideEncryption"] == "AES256"
    assert "ACL" not in document_request
    metadata = json.loads(metadata_request["Body"])
    assert metadata["metadataAttributes"]["tenant_id"] == "tenant-a"
    assert metadata["metadataAttributes"]["owner_id"] == "user-a"
    assert metadata["metadataAttributes"]["document_id"] == result.document.document_id
    assert metadata["metadataAttributes"]["document_status"] == "authorized"


def test_cross_tenant_and_cross_user_paths_are_isolated() -> None:
    document = DocumentValidator(_settings()).validate(
        filename="notes.txt",
        content=b"content",
    )
    settings = _settings()
    client = FakeS3Client()
    storage = S3DocumentStorage(settings=settings, client=client)

    tenant_b = TrustedAccessContext("tenant-b", "user-a", "user-a")
    user_b = TrustedAccessContext("tenant-a", "user-b", "user-b")
    first = storage.store(document, tenant_b, _indexing_record(document.document_id, tenant_b))
    second = storage.store(document, user_b, _indexing_record(document.document_id, user_b))

    assert first.document is not None
    assert second.document is not None
    assert first.document.document_key != second.document.document_key
    assert "tenant-b" in first.document.document_key
    assert "owners/user-b" in second.document.document_key


def test_partial_document_upload_failure_cleans_up_metadata() -> None:
    client = FakeS3Client(fail_document=True)
    settings = _settings()
    service = SecureDocumentIngestionService(
        settings=settings,
        storage=S3DocumentStorage(settings=settings, client=client),
    )

    result = service.ingest(
        filename="notes.txt",
        content=b"content",
        access_context=_context(),
        lifecycle_record=_indexing_record(),
    )

    assert result.status is IngestionStatus.STORAGE_ERROR
    assert result.error is not None
    assert result.error.code == "document_storage_failed"
    assert len(client.delete_requests) == 1
    assert client.delete_requests[0]["Bucket"] == "private-documents"


def test_missing_storage_configuration_fails_closed() -> None:
    result = S3DocumentStorage(
        settings=Settings(ingestion_enabled=True),
        client=FakeS3Client(),
    ).store(
        DocumentValidator(_settings()).validate(
            filename="notes.txt",
            content=b"content",
        ),
        _context(),
        None,
    )

    assert result.status is IngestionStatus.CONFIGURATION_ERROR


def test_ingestion_job_start_and_status_use_control_plane_payloads() -> None:
    client = FakeBedrockAgentClient()
    jobs = BedrockIngestionJobService(settings=_settings(), client=client)

    record = _indexing_record()
    context = _context()
    started = jobs.start(lifecycle_record=record, access_context=context)
    status = jobs.get_status("job-1", lifecycle_record=record, access_context=context)

    assert started.status is IngestionStatus.SUCCESS
    assert started.job is not None
    assert started.job.job_id == "job-1"
    assert client.start_requests[0]["knowledgeBaseId"] == "kb-test"
    assert client.start_requests[0]["dataSourceId"] == "ds-test"
    assert status.status is IngestionStatus.SUCCESS
    assert client.status_requests[0]["ingestionJobId"] == "job-1"


def test_ingestion_job_missing_configuration_and_failures_are_sanitized() -> None:
    disabled = BedrockIngestionJobService(settings=Settings(), client=FakeBedrockAgentClient()).start(
        lifecycle_record=None,
        access_context=None,
    )
    failed = BedrockIngestionJobService(
        settings=_settings(),
        client=FakeBedrockAgentClient(error=RuntimeError("credential detail")),
    ).start(lifecycle_record=_indexing_record(), access_context=_context())

    assert disabled.status is IngestionStatus.DISABLED
    assert failed.status is IngestionStatus.JOB_ERROR
    assert failed.error is not None
    assert "credential" not in failed.error.message.lower()


def test_ingestion_job_invalid_response_and_job_id_are_rejected() -> None:
    jobs = BedrockIngestionJobService(
        settings=_settings(),
        client=FakeBedrockAgentClient(start_response={"ingestionJob": {}}),
    )

    record = _indexing_record()
    context = _context()
    invalid = jobs.start(lifecycle_record=record, access_context=context)
    invalid_id = jobs.get_status("", lifecycle_record=record, access_context=context)

    assert invalid.status is IngestionStatus.INVALID_RESPONSE
    assert invalid_id.status is IngestionStatus.VALIDATION_ERROR


def test_client_factories_are_not_called_during_construction() -> None:
    s3_factory_calls = 0
    job_factory_calls = 0

    def s3_factory(_: Settings) -> Any:
        nonlocal s3_factory_calls
        s3_factory_calls += 1
        return FakeS3Client()

    def job_factory(_: Settings) -> Any:
        nonlocal job_factory_calls
        job_factory_calls += 1
        return FakeBedrockAgentClient()

    S3DocumentStorage(settings=_settings(), client_factory=s3_factory)
    BedrockIngestionJobService(settings=_settings(), client_factory=job_factory)

    assert s3_factory_calls == 0
    assert job_factory_calls == 0


def test_pending_lifecycle_cannot_store_authorized_metadata_or_start_ingestion() -> None:
    context = _context()
    pending = DocumentLifecycleRecord(
        document_id="document-1",
        tenant_id=context.tenant_id,
        owner_id=context.owner_id,
        state=DocumentLifecycleState.INGESTION_PENDING,
        version=1,
    )
    storage_client = FakeS3Client()
    settings = _settings()
    stored = SecureDocumentIngestionService(
        settings=settings,
        storage=S3DocumentStorage(settings=settings, client=storage_client),
    ).ingest(
        filename="notes.txt",
        content=b"content",
        access_context=context,
        lifecycle_record=pending,
    )
    jobs_client = FakeBedrockAgentClient()
    job = BedrockIngestionJobService(settings=settings, client=jobs_client).start(
        lifecycle_record=pending,
        access_context=context,
    )

    assert stored.status is IngestionStatus.AUTHORIZATION_ERROR
    assert storage_client.put_requests == []
    assert job.status is IngestionStatus.AUTHORIZATION_ERROR
    assert jobs_client.start_requests == []


def test_rag_and_phase_one_imports_remain_available() -> None:
    import main
    import rag

    assert main.app is not None
    assert rag.KnowledgeBaseRetriever is not None
