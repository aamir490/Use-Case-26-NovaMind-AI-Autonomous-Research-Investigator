"""Secure document upload orchestration without automatic indexing."""

from __future__ import annotations

import hashlib
from dataclasses import replace

from config import SETTINGS, Settings
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.models import (
    IngestionError,
    IngestionResult,
    IngestionStatus,
    StoredDocument,
)
from ingestion.staging_storage import S3StagingStorage
from ingestion.upload_identity import derive_document_id
from ingestion.upload_repository import UploadConflictError, UploadRepository
from ingestion.validation import DocumentValidationError, DocumentValidator
from rag.models import TrustedAccessContext


class SecureDocumentUploadService:
    """Validate, reserve, stage and confirm a private document."""

    MAX_BYTES = 3 * 1024 * 1024

    def __init__(
        self,
        *,
        repository: UploadRepository,
        storage: S3StagingStorage,
        settings: Settings = SETTINGS,
        validator: DocumentValidator | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._settings = settings

        self._validator = validator or DocumentValidator(
            replace(
                settings,
                max_document_bytes=min(
                    settings.max_document_bytes,
                    self.MAX_BYTES,
                ),
            )
        )

    def ingest(
        self,
        *,
        filename: str,
        content: bytes,
        access_context: TrustedAccessContext | None,
        declared_content_type: str | None = None,
        request_id: str | None = None,
    ) -> IngestionResult:

        if not self._settings.ingestion_enabled:
            return self._error(
                IngestionStatus.DISABLED,
                "upload_disabled",
                "Document upload is unavailable.",
            )

        if not isinstance(access_context, TrustedAccessContext):
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "trusted_context_required",
                "Document upload requires authenticated authorization.",
            )

        if (
            not isinstance(content, bytes)
            or not content
            or len(content) > min(
                self._settings.max_document_bytes,
                self.MAX_BYTES,
            )
        ):
            return self._error(
                IngestionStatus.VALIDATION_ERROR,
                "invalid_document_size",
                "Document size is invalid.",
            )

        try:
            if request_id is None:
                raise ValueError("Upload request identifier is required.")

            document_id = derive_document_id(
                context=access_context,
                request_id=request_id,
            )

            document = self._validator.validate(
                filename=filename,
                content=content,
                declared_content_type=declared_content_type,
                server_document_id=document_id,
            )

            for segment in (
                access_context.tenant_id,
                access_context.owner_id,
                document.normalized_filename,
            ):
                S3StagingStorage._safe_segment(segment)

            if len(document.normalized_filename.encode("utf-8")) > 255:
                raise DocumentValidationError(
                    "Document filename is too long."
                )

            expected_key = (
                f"novamind-staging/tenants/"
                f"{access_context.tenant_id}/owners/"
                f"{access_context.owner_id}/documents/"
                f"{document.document_id}/"
                f"{document.normalized_filename}"
            )

            if len(expected_key.encode("utf-8")) > 1024:
                raise DocumentValidationError(
                    "Document storage path is too long."
                )

        except (DocumentValidationError, ValueError):
            return self._error(
                IngestionStatus.VALIDATION_ERROR,
                "document_invalid",
                "Document validation failed.",
            )

        try:
            existing = self._repository.find_existing(
                document=document,
                context=access_context,
            )
        except UploadConflictError:
            return self._conflict()
        except Exception:
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "status_unavailable",
                "Document upload status is unavailable.",
            )

        if existing is not None:
            return self._existing_result(existing)

        try:
            record = self._repository.reserve(
                document=document,
                context=access_context,
            )
        except Exception:
            # A concurrent request or ambiguous write may have
            # created the reservation. Never repeat the write.
            try:
                existing = self._repository.find_existing(
                    document=document,
                    context=access_context,
                )
            except UploadConflictError:
                return self._conflict()
            except Exception:
                existing = None

            if existing is not None:
                return self._existing_result(existing)

            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "reservation_unconfirmed",
                "Document upload could not be confirmed.",
            )

        try:
            staged = self._storage.store(
                document=document,
                context=access_context,
                record=record,
            )
        except Exception:
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "storage_unconfirmed",
                "Document storage could not be confirmed.",
            )

        try:
            checksum = hashlib.sha256(document.content).hexdigest()

            if (
                staged.document_id != record.document_id
                or staged.key != expected_key
                or staged.sha256 != checksum
                or staged.size_bytes != document.size_bytes
                or not staged.version_id
                or staged.version_id == "null"
            ):
                raise ValueError(
                    "Document storage confirmation is invalid."
                )

            self._repository.confirm_upload(
                record=record,
                context=access_context,
                staging_key=staged.key,
                staging_version=staged.version_id,
                content_sha256=checksum,
            )
        except Exception:
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "confirmation_unavailable",
                "Document upload confirmation is unavailable.",
            )

        return IngestionResult(
            status=IngestionStatus.SUCCESS,
            document=StoredDocument(
                document_id=document.document_id,
                document_key=staged.key,
                metadata_key="",
            ),
        )

    @classmethod
    def _existing_result(
        cls,
        record: DocumentLifecycleRecord,
    ) -> IngestionResult:
        if record.state in {
            DocumentLifecycleState.UPLOAD_ACCEPTED,
            DocumentLifecycleState.INGESTION_PENDING,
            DocumentLifecycleState.INDEXING,
            DocumentLifecycleState.AUTHORIZED,
        }:
            return IngestionResult(
                status=IngestionStatus.SUCCESS,
                document=StoredDocument(
                    document_id=record.document_id,
                    document_key="",
                    metadata_key="",
                ),
            )

        if record.state is DocumentLifecycleState.INGESTION_FAILED:
            return cls._error(
                IngestionStatus.STORAGE_ERROR,
                "ingestion_failed",
                "Document ingestion previously failed.",
            )

        if record.state is DocumentLifecycleState.CREATED:
            return cls._error(
                IngestionStatus.STORAGE_ERROR,
                "upload_unconfirmed",
                "Upload confirmation is pending or requires reconciliation.",
            )

        return cls._conflict()

    @classmethod
    def _conflict(cls) -> IngestionResult:
        return cls._error(
            IngestionStatus.VALIDATION_ERROR,
            "upload_conflict",
            "Upload request conflicts with an existing document.",
        )

    @staticmethod
    def _error(
        status: IngestionStatus,
        code: str,
        message: str,
    ) -> IngestionResult:
        return IngestionResult(
            status=status,
            error=IngestionError(
                code=code,
                message=message,
            ),
        )
