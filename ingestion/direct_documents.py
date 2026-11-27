"""Bounded direct Bedrock Knowledge Base document operations for future workers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from config import SETTINGS, Settings
from ingestion.client import create_direct_bedrock_agent_client
from ingestion.lifecycle import DocumentLifecycleState
from ingestion.work import IngestionWork


class DirectDocumentStatus(StrEnum):
    """Sanitized result classes for durable worker scheduling decisions."""

    INDEXED = "indexed"
    PROCESSING = "processing"
    PARTIAL = "partial"
    FAILED = "failed"
    MISSING = "missing"
    UNKNOWN = "unknown"
    RETRYABLE_ERROR = "retryable_error"
    AMBIGUOUS = "ambiguous"
    INVALID_RESPONSE = "invalid_response"
    CONFIGURATION_ERROR = "configuration_error"
    CLAIM_INVALID = "claim_invalid"


@dataclass(frozen=True, slots=True)
class VerifiedIndexingEvidence:
    """Only an exact INDEXED status may produce this evidence."""

    knowledge_base_id: str
    data_source_id: str
    document_id: str
    source_uri: str


@dataclass(frozen=True, slots=True)
class DirectDocumentResult:
    """Bounded document-operation result with no raw provider exception details."""

    status: DirectDocumentStatus
    provider_status: str | None = None
    evidence: VerifiedIndexingEvidence | None = None
    error_code: str | None = None

    @property
    def confirmed_indexed(self) -> bool:
        return self.status is DirectDocumentStatus.INDEXED and self.evidence is not None


class DirectKnowledgeBaseDocumentService:
    """Submit or inspect exactly one immutable source; never changes lifecycle state."""

    _PROCESSING_STATUSES = frozenset(
        {
            "PENDING",
            "STARTING",
            "IN_PROGRESS",
            "DELETING",
            "DELETE_IN_PROGRESS",
        }
    )
    _PARTIAL_STATUSES = frozenset({"PARTIALLY_INDEXED", "METADATA_PARTIALLY_INDEXED"})
    _FAILURE_STATUSES = frozenset({"FAILED", "METADATA_UPDATE_FAILED", "IGNORED"})
    _RETRYABLE_CODES = frozenset(
        {
            "InternalServerException",
            "LimitExceededException",
            "RequestTimeout",
            "RequestTimeoutException",
            "ServiceUnavailableException",
            "ThrottlingException",
            "TooManyRequestsException",
        }
    )
    _TERMINAL_CODES = frozenset(
        {
            "AccessDeniedException",
            "ConflictException",
            "ResourceNotFoundException",
            "ValidationException",
        }
    )
    _AMBIGUOUS_EXCEPTION_NAMES = frozenset(
        {
            "ConnectTimeoutError",
            "ConnectionClosedError",
            "EndpointConnectionError",
            "ReadTimeoutError",
        }
    )

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        client: Any | None = None,
        client_factory: Callable[[Settings], Any] | None = create_direct_bedrock_agent_client,
    ) -> None:
        self._settings = settings
        self._client = client
        self._client_factory = client_factory

    def submit(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: datetime | None = None,
    ) -> DirectDocumentResult:
        """Perform one idempotent document submission with the persisted client token."""

        prepared = self._prepare(work=work, worker_id=worker_id, now=now)
        if isinstance(prepared, DirectDocumentResult):
            return prepared
        source_uri, metadata_uri = prepared
        request = {
            "knowledgeBaseId": self._settings.knowledge_base_id,
            "dataSourceId": self._settings.knowledge_base_data_source_id,
            "clientToken": work.client_token,
            "documents": [
                {
                    "content": {
                        "dataSourceType": "S3",
                        "s3": {
                            "s3Location": {"uri": source_uri},
                        },
                    },
                    "metadata": {
                        "type": "S3_LOCATION",
                        "s3Location": {
                            "uri": metadata_uri,
                            "bucketOwnerAccountId": self._settings.aws_account_id,
                        },
                    },
                }
            ],
        }
        try:
            response = self._client_for_operation().ingest_knowledge_base_documents(**request)
        except Exception as exc:
            return self._exception_result(exc, operation="submission")
        return self._response_result(response=response, work=work, source_uri=source_uri)

    def get_status(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: datetime | None = None,
    ) -> DirectDocumentResult:
        """Perform one status read; scheduling and repeated polling remain external."""

        prepared = self._prepare(work=work, worker_id=worker_id, now=now)
        if isinstance(prepared, DirectDocumentResult):
            return prepared
        source_uri, _ = prepared
        request = {
            "knowledgeBaseId": self._settings.knowledge_base_id,
            "dataSourceId": self._settings.knowledge_base_data_source_id,
            "documentIdentifiers": [
                {
                    "dataSourceType": "S3",
                    "s3": {"uri": source_uri},
                }
            ],
        }
        try:
            response = self._client_for_operation().get_knowledge_base_documents(**request)
        except Exception as exc:
            return self._exception_result(exc, operation="status")
        return self._response_result(response=response, work=work, source_uri=source_uri)

    def _prepare(
        self,
        *,
        work: IngestionWork,
        worker_id: str,
        now: datetime | None,
    ) -> tuple[str, str] | DirectDocumentResult:
        configuration_error = self._configuration_error()
        if configuration_error is not None:
            return configuration_error
        if self._client is None and self._client_factory is None:
            return self._result(DirectDocumentStatus.RETRYABLE_ERROR, "client_unavailable")
        if not self._valid_claim(work=work, worker_id=worker_id, now=now):
            return self._result(DirectDocumentStatus.CLAIM_INVALID, "indexing_claim_invalid")
        source_uris = self._source_uris(work)
        if source_uris is None:
            return self._result(DirectDocumentStatus.CLAIM_INVALID, "immutable_source_invalid")
        return source_uris

    def _configuration_error(self) -> DirectDocumentResult | None:
        if not self._settings.knowledge_base_id or not self._settings.knowledge_base_data_source_id:
            return self._result(DirectDocumentStatus.CONFIGURATION_ERROR, "knowledge_base_not_configured")
        if not self._settings.document_bucket or not self._valid_account_id(self._settings.aws_account_id):
            return self._result(DirectDocumentStatus.CONFIGURATION_ERROR, "document_bucket_not_configured")
        return None

    def _valid_claim(self, *, work: IngestionWork, worker_id: str, now: datetime | None) -> bool:
        if (
            not isinstance(work, IngestionWork)
            or work.lifecycle_state is not DocumentLifecycleState.INDEXING
            or not isinstance(worker_id, str)
            or not worker_id
            or work.lease_owner != worker_id
            or not work.lease_expires_at
        ):
            return False
        try:
            expires_at = _parse_timestamp(work.lease_expires_at)
        except ValueError:
            return False
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            return False
        return expires_at > current.astimezone(UTC)

    def _source_uris(self, work: IngestionWork) -> tuple[str, str] | None:
        fields = (
            work.immutable_source_key,
            work.immutable_source_version,
            work.immutable_source_sha256,
            work.immutable_metadata_key,
            work.immutable_metadata_version,
            work.immutable_metadata_sha256,
        )
        if any(not isinstance(value, str) or not value for value in fields):
            return None
        if work.filename in {".", ".."} or any(
            character in work.filename for character in ("/", "\\", "\x00")
        ):
            return None
        expected_key = (
            f"novamind-documents/tenants/{work.tenant_id}/owners/{work.owner_id}/"
            f"documents/{work.document_id}/immutable/{work.operation_id}/"
            f"{work.content_sha256}/{work.filename}"
        )
        if (
            len(expected_key.encode("utf-8")) > 1024
            or work.immutable_source_key != expected_key
            or work.immutable_source_sha256 != work.content_sha256
            or work.immutable_metadata_key != f"{expected_key}.metadata.json"
            or not _valid_sha256(work.immutable_metadata_sha256)
        ):
            return None
        source_uri = f"s3://{self._settings.document_bucket}/{expected_key}"
        return source_uri, f"{source_uri}.metadata.json"

    def _client_for_operation(self) -> Any:
        return self._client or self._client_factory(self._settings)

    def _response_result(
        self,
        *,
        response: Any,
        work: IngestionWork,
        source_uri: str,
    ) -> DirectDocumentResult:
        detail = _verified_document_detail(
            response=response,
            knowledge_base_id=self._settings.knowledge_base_id,
            data_source_id=self._settings.knowledge_base_data_source_id,
            source_uri=source_uri,
        )
        if detail is None:
            return self._result(DirectDocumentStatus.INVALID_RESPONSE, "document_response_invalid")
        status = detail["status"]
        if status == "INDEXED":
            return DirectDocumentResult(
                status=DirectDocumentStatus.INDEXED,
                provider_status=status,
                evidence=VerifiedIndexingEvidence(
                    knowledge_base_id=self._settings.knowledge_base_id,
                    data_source_id=self._settings.knowledge_base_data_source_id,
                    document_id=work.document_id,
                    source_uri=source_uri,
                ),
            )
        if status in self._PROCESSING_STATUSES:
            return self._result(DirectDocumentStatus.PROCESSING, provider_status=status)
        if status in self._PARTIAL_STATUSES:
            return self._result(DirectDocumentStatus.PARTIAL, provider_status=status)
        if status in self._FAILURE_STATUSES:
            return self._result(DirectDocumentStatus.FAILED, provider_status=status)
        if status == "NOT_FOUND":
            return self._result(DirectDocumentStatus.MISSING, provider_status=status)
        return self._result(DirectDocumentStatus.UNKNOWN, provider_status=status)

    def _exception_result(self, exc: Exception, *, operation: str) -> DirectDocumentResult:
        code = _provider_error_code(exc)
        if code in self._RETRYABLE_CODES:
            return self._result(DirectDocumentStatus.RETRYABLE_ERROR, f"{operation}_retryable")
        if code in self._TERMINAL_CODES:
            return self._result(DirectDocumentStatus.FAILED, f"{operation}_rejected")
        if type(exc).__name__ in self._AMBIGUOUS_EXCEPTION_NAMES or code is None:
            return self._result(DirectDocumentStatus.AMBIGUOUS, f"{operation}_ambiguous")
        return self._result(DirectDocumentStatus.AMBIGUOUS, f"{operation}_ambiguous")

    @staticmethod
    def _result(
        status: DirectDocumentStatus,
        error_code: str | None = None,
        provider_status: str | None = None,
    ) -> DirectDocumentResult:
        return DirectDocumentResult(status=status, provider_status=provider_status, error_code=error_code)

    @staticmethod
    def _valid_account_id(value: str) -> bool:
        return isinstance(value, str) and value.isdecimal() and len(value) == 12


def _parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    if timestamp.tzinfo is None:
        raise ValueError("Timestamp must be timezone-aware.")
    return timestamp.astimezone(UTC)


def _valid_sha256(value: str | None) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _provider_error_code(exc: Exception) -> str | None:
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, Mapping) else None
    code = error.get("Code") if isinstance(error, Mapping) else None
    return code if isinstance(code, str) else None


def _verified_document_detail(
    *,
    response: Any,
    knowledge_base_id: str,
    data_source_id: str,
    source_uri: str,
) -> Mapping[str, Any] | None:
    details = response.get("documentDetails") if isinstance(response, Mapping) else None
    if not isinstance(details, list) or len(details) != 1 or not isinstance(details[0], Mapping):
        return None
    detail = details[0]
    identifier = detail.get("identifier")
    s3 = identifier.get("s3") if isinstance(identifier, Mapping) else None
    if (
        detail.get("knowledgeBaseId") != knowledge_base_id
        or detail.get("dataSourceId") != data_source_id
        or detail.get("status") is None
        or not isinstance(detail.get("status"), str)
        or not isinstance(identifier, Mapping)
        or identifier.get("dataSourceType") != "S3"
        or not isinstance(s3, Mapping)
        or s3.get("uri") != source_uri
    ):
        return None
    return detail
