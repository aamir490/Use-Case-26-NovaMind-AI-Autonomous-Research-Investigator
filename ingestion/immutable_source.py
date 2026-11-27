"""Prepare immutable, tenant-bound S3 sources for future direct KB indexing."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from config import SETTINGS, Settings
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.metadata import build_bedrock_metadata
from ingestion.models import ValidatedDocument
from ingestion.validation import DocumentValidator
from ingestion.work import IngestionWork
from rag.models import TrustedAccessContext

MAX_SOURCE_BYTES = 3 * 1024 * 1024
SOURCE_PREFIX = "novamind-documents"
STAGING_PREFIX = "novamind-staging"


class SourcePreparationError(RuntimeError):
    """Base class for sanitized immutable-source failures."""


class SourcePreparationUnavailable(SourcePreparationError):
    """A temporary S3 failure; retain work for a bounded retry."""


class SourceIntegrityConflict(SourcePreparationError):
    """Confirmed content or metadata conflict; do not overwrite or authorize."""


class S3SourceClient(Protocol):
    def get_object(self, **kwargs: Any) -> dict[str, Any]: ...

    def head_object(self, **kwargs: Any) -> dict[str, Any]: ...

    def put_object(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ImmutableSourceEvidence:
    source_uri: str
    source_key: str
    source_version: str
    source_sha256: str
    metadata_key: str
    metadata_version: str
    metadata_sha256: str


class ImmutableSourcePreparer:
    """Copy exact staging versions into never-overwritten direct-indexing sources."""

    def __init__(
        self,
        *,
        client: S3SourceClient,
        bucket_name: str,
        account_id: str,
        settings: Settings = SETTINGS,
        validator: DocumentValidator | None = None,
    ) -> None:
        if not isinstance(bucket_name, str) or not bucket_name:
            raise ValueError("Document bucket is required.")
        if not isinstance(account_id, str) or len(account_id) != 12 or not account_id.isdecimal():
            raise ValueError("AWS account identifier is invalid.")
        self._client = client
        self._bucket = bucket_name
        self._account_id = account_id
        self._settings = settings
        self._validator = validator or DocumentValidator(settings)

    def prepare(self, *, work: IngestionWork, worker_id: str) -> ImmutableSourceEvidence:
        """Read, hash, and preserve exactly one claimed upload without overwriting S3."""

        self._validate_claim(work, worker_id)
        self._validate_staging_key(work)
        self._verify_staging_head(work)
        content = self._read_staging_content(work)
        document = self._validated_document(work, content)
        source_key = self._source_key(work, document.normalized_filename)
        metadata_key = f"{source_key}.metadata.json"
        metadata = self._metadata(work, document)

        metadata_version = self._ensure_object(
            key=metadata_key,
            body=metadata,
            content_type="application/json",
        )
        source_version = self._ensure_object(
            key=source_key,
            body=content,
            content_type=document.content_type,
        )
        return ImmutableSourceEvidence(
            source_uri=f"s3://{self._bucket}/{source_key}",
            source_key=source_key,
            source_version=source_version,
            source_sha256=_sha256_hex(content),
            metadata_key=metadata_key,
            metadata_version=metadata_version,
            metadata_sha256=_sha256_hex(metadata),
        )

    def _validate_claim(self, work: IngestionWork, worker_id: str) -> None:
        if (
            not isinstance(work, IngestionWork)
            or work.lifecycle_state is not DocumentLifecycleState.INDEXING
            or not isinstance(worker_id, str)
            or not worker_id
            or work.lease_owner != worker_id
            or not work.lease_expires_at
        ):
            raise ValueError("A claimed indexing work record is required.")

    def _validate_staging_key(self, work: IngestionWork) -> None:
        segments = (work.tenant_id, work.owner_id, work.document_id, work.filename)
        for segment in segments + (work.operation_id, work.content_sha256):
            self._safe_segment(segment)
        expected = (
            f"{STAGING_PREFIX}/tenants/{work.tenant_id}/owners/{work.owner_id}/"
            f"documents/{work.document_id}/{work.filename}"
        )
        if work.staging_key != expected:
            raise SourceIntegrityConflict("Document staging ownership could not be confirmed.")

    def _verify_staging_head(self, work: IngestionWork) -> None:
        try:
            head = self._client.head_object(
                Bucket=self._bucket,
                Key=work.staging_key,
                VersionId=work.staging_version,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            if self._is_not_found(exc):
                raise SourceIntegrityConflict("Exact staging version is unavailable.") from exc
            raise SourcePreparationUnavailable("Document staging is unavailable.") from exc
        self._verify_object_response(
            head,
            version_id=work.staging_version,
            content=work.content_sha256,
            size_bytes=work.size_bytes,
            content_type=work.content_type,
        )

    def _read_staging_content(self, work: IngestionWork) -> bytes:
        try:
            response = self._client.get_object(
                Bucket=self._bucket,
                Key=work.staging_key,
                VersionId=work.staging_version,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            if self._is_not_found(exc):
                raise SourceIntegrityConflict("Exact staging version is unavailable.") from exc
            raise SourcePreparationUnavailable("Document staging is unavailable.") from exc
        self._verify_object_response(
            response,
            version_id=work.staging_version,
            content=work.content_sha256,
            size_bytes=work.size_bytes,
            content_type=work.content_type,
        )
        body = response.get("Body")
        if not hasattr(body, "read"):
            raise SourcePreparationUnavailable("Document staging response is invalid.")
        content = self._read_bounded(body)
        if len(content) != work.size_bytes or _sha256_hex(content) != work.content_sha256:
            raise SourceIntegrityConflict("Document staging integrity could not be confirmed.")
        return content

    def _validated_document(self, work: IngestionWork, content: bytes) -> ValidatedDocument:
        try:
            document = self._validator.validate(
                filename=work.filename,
                content=content,
                declared_content_type=work.content_type,
                server_document_id=work.document_id,
            )
        except Exception as exc:
            raise SourceIntegrityConflict("Document content validation could not be confirmed.") from exc
        if document.size_bytes != work.size_bytes:
            raise SourceIntegrityConflict("Document source size could not be confirmed.")
        return document

    def _metadata(self, work: IngestionWork, document: ValidatedDocument) -> bytes:
        record = DocumentLifecycleRecord(
            document_id=work.document_id,
            tenant_id=work.tenant_id,
            owner_id=work.owner_id,
            state=DocumentLifecycleState.INDEXING,
            version=work.lifecycle_version,
            filename=work.filename,
            content_type=work.content_type,
            size_bytes=work.size_bytes,
            uploaded_at=work.uploaded_at,
            staging_key=work.staging_key,
            staging_version=work.staging_version,
            content_sha256=work.content_sha256,
            ingestion_operation_id=work.operation_id,
            ingestion_client_token=work.client_token,
            ingestion_lease_owner=work.lease_owner,
            ingestion_lease_expires_at=work.lease_expires_at,
            ingestion_attempt_count=work.attempt_count,
            ingestion_next_attempt_at=work.next_attempt_at,
        )
        try:
            uploaded_at = _parse_timestamp(work.uploaded_at)
            metadata = build_bedrock_metadata(
                document,
                TrustedAccessContext(work.tenant_id, work.owner_id, work.owner_id),
                lifecycle_record=record,
                settings=self._settings,
                uploaded_at=uploaded_at,
            )
        except Exception as exc:
            raise SourceIntegrityConflict("Document metadata could not be prepared.") from exc
        if metadata.startswith(b"\xef\xbb\xbf"):
            raise SourceIntegrityConflict("Document metadata encoding is invalid.")
        return metadata

    def _source_key(self, work: IngestionWork, filename: str) -> str:
        for segment in (
            work.tenant_id,
            work.owner_id,
            work.document_id,
            work.operation_id,
            work.content_sha256,
            filename,
        ):
            self._safe_segment(segment)
        key = (
            f"{SOURCE_PREFIX}/tenants/{work.tenant_id}/owners/{work.owner_id}/"
            f"documents/{work.document_id}/immutable/{work.operation_id}/"
            f"{work.content_sha256}/{filename}"
        )
        if len(key.encode("utf-8")) > 1024:
            raise SourceIntegrityConflict("Document source key is too long.")
        return key

    def _ensure_object(self, *, key: str, body: bytes, content_type: str) -> str:
        checksum_hex = _sha256_hex(body)
        checksum_b64 = _sha256_b64(body)
        try:
            response = self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentLength=len(body),
                ContentType=content_type,
                ServerSideEncryption="AES256",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum_b64,
                IfNoneMatch="*",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            if self._is_precondition_failed(exc):
                existing = self._head_current(key)
                if existing is not None:
                    return self._verify_existing(
                        key=key,
                        head=existing,
                        body=body,
                        content_type=content_type,
                    )
                raise SourcePreparationUnavailable("Document source write is unavailable.") from exc
            raise SourcePreparationUnavailable("Document source write is unavailable.") from exc
        version_id = response.get("VersionId") if isinstance(response, dict) else None
        if not isinstance(version_id, str) or not version_id or version_id == "null":
            raise SourcePreparationUnavailable("Document source write could not be confirmed.")
        try:
            head = self._client.head_object(
                Bucket=self._bucket,
                Key=key,
                VersionId=version_id,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            raise SourcePreparationUnavailable("Document source write is unavailable.") from exc
        self._verify_object_response(
            head,
            version_id=version_id,
            content=checksum_hex,
            size_bytes=len(body),
            content_type=content_type,
        )
        return version_id

    def _head_current(self, key: str) -> dict[str, Any] | None:
        try:
            response = self._client.head_object(
                Bucket=self._bucket,
                Key=key,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            if self._is_not_found(exc):
                return None
            raise SourcePreparationUnavailable("Document source is unavailable.") from exc
        if not isinstance(response, dict):
            raise SourcePreparationUnavailable("Document source response is invalid.")
        return response

    def _verify_existing(
        self,
        *,
        key: str,
        head: dict[str, Any],
        body: bytes,
        content_type: str,
    ) -> str:
        version_id = head.get("VersionId")
        if not isinstance(version_id, str) or not version_id or version_id == "null":
            raise SourceIntegrityConflict("Existing document source version is invalid.")
        self._verify_object_response(
            head,
            version_id=version_id,
            content=_sha256_hex(body),
            size_bytes=len(body),
            content_type=content_type,
        )
        try:
            response = self._client.get_object(
                Bucket=self._bucket,
                Key=key,
                VersionId=version_id,
                ChecksumMode="ENABLED",
                ExpectedBucketOwner=self._account_id,
            )
        except Exception as exc:
            raise SourcePreparationUnavailable("Existing document source is unavailable.") from exc
        self._verify_object_response(
            response,
            version_id=version_id,
            content=_sha256_hex(body),
            size_bytes=len(body),
            content_type=content_type,
        )
        existing_body = self._read_bounded(response.get("Body"))
        if existing_body != body:
            raise SourceIntegrityConflict("Existing document source conflicts with verified content.")
        return version_id

    def _verify_object_response(
        self,
        response: dict[str, Any],
        *,
        version_id: str,
        content: str,
        size_bytes: int,
        content_type: str,
    ) -> None:
        if (
            not isinstance(response, dict)
            or response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 200
            or response.get("VersionId") != version_id
            or response.get("ContentLength") != size_bytes
            or response.get("ContentType") != content_type
            or response.get("ChecksumSHA256") != _hex_to_b64(content)
            or response.get("ServerSideEncryption") != "AES256"
            or response.get("DeleteMarker", False)
        ):
            raise SourceIntegrityConflict("Document source integrity could not be confirmed.")

    @staticmethod
    def _read_bounded(body: Any) -> bytes:
        if not hasattr(body, "read"):
            raise SourcePreparationUnavailable("Document source response is invalid.")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = body.read(min(64 * 1024, MAX_SOURCE_BYTES + 1 - total))
            if not isinstance(chunk, bytes):
                raise SourcePreparationUnavailable("Document source response is invalid.")
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                raise SourceIntegrityConflict("Document source exceeds the permitted size.")
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _safe_segment(value: str) -> None:
        if (
            not isinstance(value, str)
            or not value
            or value in {".", ".."}
            or any(character in "/\\" or ord(character) < 32 or ord(character) == 127 for character in value)
        ):
            raise SourceIntegrityConflict("Document source path is invalid.")

    @staticmethod
    def _is_not_found(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
        return code in {"404", "NoSuchKey", "NotFound"}

    @staticmethod
    def _is_precondition_failed(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
        return code in {"412", "PreconditionFailed", "ConditionalRequestConflict"}


def _parse_timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise SourceIntegrityConflict("Document upload timestamp is invalid.")
    if not (value.endswith("Z") or value.endswith("+00:00")):
        raise SourceIntegrityConflict("Document upload timestamp is invalid.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SourceIntegrityConflict("Document upload timestamp is invalid.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise SourceIntegrityConflict("Document upload timestamp is invalid.")
    return parsed.astimezone(UTC)


def _sha256_hex(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_b64(value: bytes) -> str:
    return base64.b64encode(hashlib.sha256(value).digest()).decode("ascii")


def _hex_to_b64(value: str) -> str:
    return base64.b64encode(bytes.fromhex(value)).decode("ascii")
