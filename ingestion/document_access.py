"""Bounded, owner-authorized reads of exact immutable document versions."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from auth.models import AuthenticatedUser
from ingestion.document_repository import DocumentRepository
from ingestion.lifecycle import require_retrieval_eligible

MAX_BYTES = 3_145_728
_FORMATS = {"txt", "md", "pdf", "docx"}
_SEGMENT = re.compile(r"[A-Za-z0-9_-]{1,256}")
_HEX = re.compile(r"[0-9a-f]{64}")
_OPERATION = re.compile(r"d3-index-[0-9a-f]{32}")


class AccessUnavailable(RuntimeError):
    """No verified source is available or source integrity failed."""


class AccessNotFound(RuntimeError):
    """Missing or inaccessible document; identical response for other owners."""


class PreviewUnsupported(RuntimeError):
    """Only safe UTF-8 text previews are currently supported."""


@dataclass(frozen=True, slots=True)
class DocumentContent:
    filename: str
    content: bytes

    @property
    def disposition(self) -> str:
        # RFC 5987: never interpolate untrusted characters into raw headers.
        return "attachment; filename*=UTF-8''" + quote(self.filename, safe="")


def _filename(value: str | None) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 255
        or value != value.strip()
        or value.startswith(".")
        or any(c in value for c in '/\\:*?"<>|')
        or any(not c.isprintable() for c in value)
        or value.rpartition(".")[2].lower() not in _FORMATS
    ):
        raise AccessUnavailable("Document source unavailable.")
    return value


class DocumentAccessService:
    def __init__(
        self, *, repository: DocumentRepository, client: Any,
        bucket_name: str, account_id: str, max_bytes: int = MAX_BYTES,
    ) -> None:
        if not bucket_name or not re.fullmatch(r"[0-9]{12}", account_id):
            raise ValueError("Document access configuration is invalid.")
        if type(max_bytes) is not int or not 0 < max_bytes <= MAX_BYTES:
            raise ValueError("Document access size limit is invalid.")
        self._repository = repository
        self._client = client
        self._bucket = bucket_name
        self._account = account_id
        self._max_bytes = max_bytes

    def read(self, *, user: AuthenticatedUser, document_id: str, preview: bool) -> DocumentContent:
        context = user.principal.access_context
        owned = self._repository.get_owned_access_record(context=context, document_id=document_id)
        if owned is None:
            raise AccessNotFound("Document not found.")
        record, legacy_version, legacy_sha256 = owned
        try:
            require_retrieval_eligible(record, user)
        except ValueError as exc:
            raise AccessNotFound("Document not found.") from exc
        name = _filename(record.filename)
        if preview and name.rpartition(".")[2].lower() not in {"txt", "md"}:
            raise PreviewUnsupported("Preview is not available for this format.")
        size = record.size_bytes
        if (
            type(size) is not int or not 0 < size <= self._max_bytes
            or not _SEGMENT.fullmatch(record.tenant_id)
            or not _SEGMENT.fullmatch(record.owner_id)
        ):
            raise AccessUnavailable("Document source unavailable.")
        prefix = (
            f"novamind-documents/tenants/{record.tenant_id}/owners/{record.owner_id}/"
            f"documents/{record.document_id}/"
        )
        operation = record.ingestion_operation_id
        if operation:
            checksum = record.immutable_source_sha256
            version = record.immutable_source_version
            if (
                not checksum or not _HEX.fullmatch(checksum)
                or checksum != record.content_sha256
                or not _OPERATION.fullmatch(operation)
            ):
                raise AccessUnavailable("Document source unavailable.")
            canonical = f"{prefix}immutable/{operation}/{checksum}/{name}"
            if record.immutable_source_key != canonical:
                raise AccessUnavailable("Document source unavailable.")
        else:
            # Legacy TXT documents require separately verified, server-managed
            # version and checksum evidence. Never use the latest object.
            if any((record.staging_key, record.immutable_source_key, record.content_sha256)):
                raise AccessUnavailable("Document source unavailable.")
            if name.rpartition(".")[2] != "txt":
                raise AccessUnavailable("Document source unavailable.")
            version, checksum = legacy_version, legacy_sha256
            canonical = prefix + name
        if not version or version == "null" or not checksum or not _HEX.fullmatch(checksum):
            raise AccessUnavailable("Document source unavailable.")
        result = self._client.get_object(
            Bucket=self._bucket, Key=canonical, VersionId=version,
            ExpectedBucketOwner=self._account,
        )
        stream = result["Body"]
        try:
            if (
                result.get("VersionId") != version
                or result.get("ContentLength") != size
                or result.get("ServerSideEncryption") != "AES256"
            ):
                raise AccessUnavailable("Document source unavailable.")
            data = stream.read(size + 1)
        finally:
            stream.close()
        if len(data) != size or hashlib.sha256(data).hexdigest() != checksum:
            raise AccessUnavailable("Document source unavailable.")
        if preview:
            try:
                data.decode("utf-8-sig", errors="strict")
            except UnicodeDecodeError as exc:
                raise PreviewUnsupported("Preview is not available for this encoding.") from exc
        # Recheck after storage read to narrow the revocation race window.
        current = self._repository.get_owned_access_record(context=context, document_id=document_id)
        if current != owned:
            raise AccessNotFound("Document not found.")
        return DocumentContent(filename=name, content=data)
