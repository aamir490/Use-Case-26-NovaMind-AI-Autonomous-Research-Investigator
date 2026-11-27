"""Server-controlled Bedrock S3 data-source metadata generation."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from config import SETTINGS, Settings
from ingestion.lifecycle import (
    DocumentAuthorizationError,
    DocumentLifecycleRecord,
    require_indexing_eligible,
)
from ingestion.models import ValidatedDocument
from rag.models import TrustedAccessContext


class MetadataGenerationError(ValueError):
    """Safe metadata failure for bounded Bedrock connector sidecar files."""


def build_metadata_attributes(
    *,
    document_id: str,
    access_context: TrustedAccessContext,
    title: str,
    document_type: str,
    uploaded_at: datetime,
) -> dict[str, str]:
    """Return the fixed, retrieval-filterable metadata contract in a stable order."""

    if (
        not isinstance(access_context, TrustedAccessContext)
        or not all(isinstance(value, str) and value for value in (document_id, title, document_type))
        or not isinstance(uploaded_at, datetime)
        or uploaded_at.tzinfo is None
    ):
        raise MetadataGenerationError("Document metadata authorization is invalid.")
    return {
        "tenant_id": access_context.tenant_id,
        "owner_id": access_context.owner_id,
        "document_id": document_id,
        "document_status": "authorized",
        "title": title,
        "upload_timestamp": uploaded_at.isoformat(),
        "document_type": document_type,
    }


def build_bedrock_metadata(
    document: ValidatedDocument,
    access_context: TrustedAccessContext,
    *,
    lifecycle_record: DocumentLifecycleRecord,
    settings: Settings = SETTINGS,
    uploaded_at: datetime | None = None,
) -> bytes:
    """Create metadata only for a trusted record that is ready to be indexed."""

    try:
        require_indexing_eligible(lifecycle_record, access_context)
    except DocumentAuthorizationError as exc:
        raise MetadataGenerationError("Document metadata authorization is invalid.") from exc
    if lifecycle_record.document_id != document.document_id:
        raise MetadataGenerationError("Document metadata authorization is invalid.")
    timestamp = uploaded_at or datetime.now(UTC)
    metadata = {
        "metadataAttributes": build_metadata_attributes(
            document_id=document.document_id,
            access_context=access_context,
            title=document.normalized_filename,
            document_type=document.document_format.value,
            uploaded_at=timestamp,
        )
    }
    encoded = json.dumps(
        metadata,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > settings.metadata_max_bytes:
        raise MetadataGenerationError("Document metadata exceeds the permitted size.")
    return encoded
