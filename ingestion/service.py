"""Phase 2B orchestration for explicit validated document storage."""

from __future__ import annotations

from config import SETTINGS, Settings
from ingestion.lifecycle import DocumentAuthorizationError, DocumentLifecycleRecord, require_indexing_eligible
from ingestion.models import IngestionError, IngestionResult, IngestionStatus
from ingestion.storage import S3DocumentStorage
from ingestion.validation import DocumentValidationError, DocumentValidator
from rag.models import TrustedAccessContext


class SecureDocumentIngestionService:
    """Validate and store one private document; no automatic job triggering."""

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        validator: DocumentValidator | None = None,
        storage: S3DocumentStorage | None = None,
    ) -> None:
        self._settings = settings
        self._validator = validator or DocumentValidator(settings)
        self._storage = storage or S3DocumentStorage(settings=settings)

    def ingest(
        self,
        *,
        filename: str,
        content: bytes,
        access_context: TrustedAccessContext | None,
        lifecycle_record: DocumentLifecycleRecord | None,
        declared_content_type: str | None = None,
    ) -> IngestionResult:
        if not self._settings.ingestion_enabled:
            return self._error(
                IngestionStatus.DISABLED,
                "ingestion_disabled",
                "Document ingestion is disabled.",
            )
        if not isinstance(access_context, TrustedAccessContext):
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "trusted_context_required",
                "Private document ingestion requires authenticated authorization.",
            )
        try:
            require_indexing_eligible(lifecycle_record, access_context)
        except DocumentAuthorizationError:
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "indexing_lifecycle_required",
                "Private document ingestion requires authorized indexing state.",
            )
        try:
            document = self._validator.validate(
                filename=filename,
                content=content,
                declared_content_type=declared_content_type,
                server_document_id=lifecycle_record.document_id,
            )
        except DocumentValidationError:
            return self._error(
                IngestionStatus.VALIDATION_ERROR,
                "document_invalid",
                "Document validation failed.",
            )
        return self._storage.store(document, access_context, lifecycle_record)

    @staticmethod
    def _error(
        status: IngestionStatus,
        code: str,
        message: str,
    ) -> IngestionResult:
        return IngestionResult(
            status=status,
            error=IngestionError(code=code, message=message),
        )
