"""Injected S3 storage adapter for validated private documents."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from config import SETTINGS, Settings
from ingestion.client import create_s3_client
from ingestion.lifecycle import DocumentLifecycleRecord
from ingestion.metadata import MetadataGenerationError, build_bedrock_metadata
from ingestion.models import (
    IngestionError,
    IngestionResult,
    IngestionStatus,
    StoredDocument,
    ValidatedDocument,
)
from rag.models import TrustedAccessContext


class S3DocumentStorage:
    """Store a document only after server-side validation and authorization."""

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        client: Any | None = None,
        client_factory: Callable[[Settings], Any] | None = create_s3_client,
    ) -> None:
        self._settings = settings
        self._client = client
        self._client_factory = client_factory

    def store(
        self,
        document: ValidatedDocument,
        access_context: TrustedAccessContext | None,
        lifecycle_record: DocumentLifecycleRecord | None,
    ) -> IngestionResult:
        configuration_error = self._configuration_error()
        if configuration_error is not None:
            return configuration_error
        if not isinstance(access_context, TrustedAccessContext):
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "trusted_context_required",
                "Private document storage requires authenticated authorization.",
            )
        if self._client is None and self._client_factory is None:
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "storage_client_unavailable",
                "Document storage is currently unavailable.",
            )

        document_key = self._document_key(document, access_context)
        metadata_key = f"{document_key}.metadata.json"
        try:
            metadata = build_bedrock_metadata(
                document,
                access_context,
                lifecycle_record=lifecycle_record,
                settings=self._settings,
            )
        except MetadataGenerationError:
            return self._error(
                IngestionStatus.VALIDATION_ERROR,
                "metadata_invalid",
                "Document metadata is invalid.",
            )

        try:
            client = self._client or self._client_factory(self._settings)
            self._put_object(
                client,
                key=metadata_key,
                body=metadata,
                content_type="application/json",
            )
        except Exception:
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "metadata_storage_failed",
                "Document storage is currently unavailable.",
            )

        try:
            self._put_object(
                client,
                key=document_key,
                body=document.content,
                content_type=document.content_type,
            )
        except Exception:
            self._cleanup_metadata(client, metadata_key)
            return self._error(
                IngestionStatus.STORAGE_ERROR,
                "document_storage_failed",
                "Document storage is currently unavailable.",
            )

        return IngestionResult(
            status=IngestionStatus.SUCCESS,
            document=StoredDocument(
                document_id=document.document_id,
                document_key=document_key,
                metadata_key=metadata_key,
            ),
        )

    def _configuration_error(self) -> IngestionResult | None:
        if not self._settings.ingestion_enabled:
            return self._error(
                IngestionStatus.DISABLED,
                "ingestion_disabled",
                "Document ingestion is disabled.",
            )
        if not self._settings.document_bucket:
            return self._error(
                IngestionStatus.CONFIGURATION_ERROR,
                "document_bucket_not_configured",
                "Document storage is not configured.",
            )
        return None

    def _document_key(
        self,
        document: ValidatedDocument,
        access_context: TrustedAccessContext,
    ) -> str:
        prefix = self._settings.document_prefix.strip("/")
        return (
            f"{prefix}/tenants/{access_context.tenant_id}/owners/"
            f"{access_context.owner_id}/documents/{document.document_id}/"
            f"{document.normalized_filename}"
        )

    def _put_object(
        self,
        client: Any,
        *,
        key: str,
        body: bytes,
        content_type: str,
    ) -> None:
        request: dict[str, Any] = {
            "Bucket": self._settings.document_bucket,
            "Key": key,
            "Body": body,
            "ContentType": content_type,
            "ServerSideEncryption": self._settings.s3_server_side_encryption,
            "IfNoneMatch": "*",
        }
        if self._settings.s3_server_side_encryption == "aws:kms":
            if not self._settings.s3_kms_key_id:
                raise ValueError("KMS encryption requires a configured key ID.")
            request["SSEKMSKeyId"] = self._settings.s3_kms_key_id
        client.put_object(**request)

    def _cleanup_metadata(self, client: Any, metadata_key: str) -> None:
        try:
            client.delete_object(
                Bucket=self._settings.document_bucket,
                Key=metadata_key,
            )
        except Exception:
            pass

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
