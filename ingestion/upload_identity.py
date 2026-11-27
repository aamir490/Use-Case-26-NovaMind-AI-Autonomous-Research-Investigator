"""Owner-scoped identifiers for idempotent document upload requests."""

from __future__ import annotations

import json
from uuid import UUID, uuid5

from rag.models import TrustedAccessContext

UPLOAD_NAMESPACE = UUID(
    "e671ab85-89fd-4f39-92b8-8af618e36435"
)


def validate_upload_request_id(request_id: str) -> str:
    """Require a canonical UUID4 generated for one upload request."""

    if not isinstance(request_id, str) or len(request_id) != 36:
        raise ValueError("Invalid upload request identifier.")

    try:
        parsed = UUID(request_id)
    except ValueError as exc:
        raise ValueError(
            "Invalid upload request identifier."
        ) from exc

    if parsed.version != 4 or str(parsed) != request_id:
        raise ValueError("Invalid upload request identifier.")

    return request_id


def derive_document_id(
    *,
    context: TrustedAccessContext,
    request_id: str,
) -> str:
    """Derive a stable document UUID from trusted ownership and request ID."""

    if not isinstance(context, TrustedAccessContext):
        raise ValueError("Trusted access context is required.")

    validated_request_id = validate_upload_request_id(request_id)

    identity = json.dumps(
        [
            "novamind-document-upload-v1",
            context.tenant_id,
            context.owner_id,
            validated_request_id,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )

    return str(uuid5(UPLOAD_NAMESPACE, identity))
