"""Secure versioned S3 storage for validated private uploads."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ingestion.lifecycle import (
    DocumentLifecycleRecord,
    DocumentLifecycleState,
)
from ingestion.models import ValidatedDocument
from rag.models import TrustedAccessContext


class StagingStorageError(RuntimeError):
    """Sanitized staging storage or integrity failure."""


@dataclass(frozen=True, slots=True)
class StagedDocument:
    document_id: str
    key: str
    version_id: str
    sha256: str
    size_bytes: int


class S3StagingStorage:
    """Store verified private documents outside the KB source prefix."""

    PREFIX = "novamind-staging"
    MAX_BYTES = 3 * 1024 * 1024

    def __init__(
        self,
        *,
        client: Any,
        bucket_name: str,
        account_id: str,
    ) -> None:
        if not isinstance(bucket_name, str) or not bucket_name.strip():
            raise ValueError("Document bucket is required.")

        if (
            not isinstance(account_id, str)
            or len(account_id) != 12
            or not account_id.isascii()
            or not account_id.isdecimal()
        ):
            raise ValueError("AWS account identifier is invalid.")

        self._client = client
        self._bucket = bucket_name
        self._account_id = account_id

    @staticmethod
    def _safe_segment(value: str) -> str:
        if (
            not isinstance(value, str)
            or not value.strip()
            or value in {".", ".."}
            or any(
                character in "/\\"
                or ord(character) < 32
                or ord(character) == 127
                for character in value
            )
        ):
            raise ValueError("Document storage path is invalid.")

        return value

    def store(
        self,
        *,
        document: ValidatedDocument,
        context: TrustedAccessContext,
        record: DocumentLifecycleRecord,
    ) -> StagedDocument:
        if not isinstance(context, TrustedAccessContext):
            raise ValueError("Trusted access context is required.")

        if not isinstance(record, DocumentLifecycleRecord):
            raise ValueError("Document reservation is required.")

        if (
            record.document_id != document.document_id
            or record.tenant_id != context.tenant_id
            or record.owner_id != context.owner_id
            or record.state is not DocumentLifecycleState.CREATED
            or record.version != 1
        ):
            raise ValueError("Document storage authorization is invalid.")

        if str(UUID(document.document_id)) != document.document_id:
            raise ValueError("Document identifier is invalid.")

        if (
            not isinstance(document.content, bytes)
            or not document.content
            or len(document.content) != document.size_bytes
            or document.size_bytes > self.MAX_BYTES
        ):
            raise ValueError("Document content size is invalid.")

        tenant = self._safe_segment(context.tenant_id)
        owner = self._safe_segment(context.owner_id)
        filename = self._safe_segment(document.normalized_filename)

        key = (
            f"{self.PREFIX}/tenants/{tenant}/owners/{owner}/"
            f"documents/{document.document_id}/{filename}"
        )

        if len(key.encode("utf-8")) > 1024:
            raise ValueError("Document storage path is too long.")

        digest = hashlib.sha256(document.content)

        checksum_hex = digest.hexdigest()
        checksum_b64 = base64.b64encode(
            digest.digest()
        ).decode("ascii")

        try:
            result = self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=document.content,
                ContentLength=document.size_bytes,
                ContentType=document.content_type,
                ServerSideEncryption="AES256",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum_b64,
                IfNoneMatch="*",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            raise StagingStorageError(
                "Private document storage is unavailable."
            ) from exc

        version_id = result.get("VersionId")

        if (
            result.get("ResponseMetadata", {}).get("HTTPStatusCode") != 200
            or not isinstance(version_id, str)
            or not version_id
            or version_id == "null"
            or result.get("ChecksumSHA256") != checksum_b64
        ):
            raise StagingStorageError(
                "Document storage could not be confirmed."
            )

        try:
            head = self._client.head_object(
                Bucket=self._bucket,
                Key=key,
                VersionId=version_id,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            raise StagingStorageError(
                "Private document storage is unavailable."
            ) from exc

        if (
            head.get("ResponseMetadata", {}).get("HTTPStatusCode") != 200
            or head.get("VersionId") != version_id
            or head.get("ContentLength") != document.size_bytes
            or head.get("ContentType") != document.content_type
            or head.get("ChecksumSHA256") != checksum_b64
            or head.get("ServerSideEncryption") != "AES256"
            or head.get("DeleteMarker", False)
        ):
            raise StagingStorageError(
                "Document storage integrity could not be confirmed."
            )

        return StagedDocument(
            document_id=document.document_id,
            key=key,
            version_id=version_id,
            sha256=checksum_hex,
            size_bytes=document.size_bytes,
        )
