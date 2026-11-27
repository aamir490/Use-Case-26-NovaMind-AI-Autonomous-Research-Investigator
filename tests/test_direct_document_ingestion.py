"""Offline contracts for one-document Bedrock Knowledge Base ingestion operations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from botocore.session import get_session
from botocore.validate import validate_parameters

from config import Settings
from ingestion.client import create_direct_bedrock_agent_client
from ingestion.direct_documents import (
    DirectDocumentStatus,
    DirectKnowledgeBaseDocumentService,
)
from ingestion.lifecycle import DocumentLifecycleState
from ingestion.work import IngestionWork

NOW = datetime(2026, 11, 25, tzinfo=UTC)
TENANT = "tenant-a"
OWNER = "owner-a"
DOCUMENT_ID = "00dc745b-8676-53ae-80e1-647e990bdb65"
SOURCE_SHA256 = "a" * 64
METADATA_SHA256 = "b" * 64


class _ProviderError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.response = {"Error": {"Code": code}}
        super().__init__(code)


class _FakeBedrockAgent:
    def __init__(
        self,
        *,
        ingest_response: dict[str, Any] | None = None,
        status_response: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.ingest_response = ingest_response or _response("PENDING")
        self.status_response = status_response or _response("PENDING")
        self.error = error
        self.ingest_requests: list[dict[str, Any]] = []
        self.status_requests: list[dict[str, Any]] = []

    def ingest_knowledge_base_documents(self, **request: Any) -> dict[str, Any]:
        self.ingest_requests.append(request)
        if self.error is not None:
            raise self.error
        return self.ingest_response

    def get_knowledge_base_documents(self, **request: Any) -> dict[str, Any]:
        self.status_requests.append(request)
        if self.error is not None:
            raise self.error
        return self.status_response


def _settings(**overrides: Any) -> Settings:
    values = {
        "document_bucket": "ai-agent-novamind-documents-357001292388-dev",
        "aws_account_id": "357001292388",
        "knowledge_base_id": "kb-test",
        "knowledge_base_data_source_id": "ds-test",
    }
    values.update(overrides)
    return Settings(**values)


def _work(**overrides: Any) -> IngestionWork:
    operation = "d3-index-operation-1"
    source_key = (
        f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
        f"immutable/{operation}/{SOURCE_SHA256}/report.txt"
    )
    values = {
        "document_id": DOCUMENT_ID,
        "tenant_id": TENANT,
        "owner_id": OWNER,
        "lifecycle_state": DocumentLifecycleState.INDEXING,
        "lifecycle_version": 4,
        "staging_key": (
            f"novamind-staging/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/report.txt"
        ),
        "staging_version": "staging-v1",
        "content_sha256": SOURCE_SHA256,
        "filename": "report.txt",
        "content_type": "text/plain",
        "size_bytes": 24,
        "uploaded_at": "2026-11-25T00:00:00Z",
        "operation_id": operation,
        "client_token": "c" * 64,
        "attempt_count": 1,
        "next_attempt_at": "2026-11-25T00:00:00Z",
        "lease_owner": "worker-a",
        "lease_expires_at": "2026-11-25T00:05:00Z",
        "immutable_source_key": source_key,
        "immutable_source_version": "source-v1",
        "immutable_source_sha256": SOURCE_SHA256,
        "immutable_metadata_key": f"{source_key}.metadata.json",
        "immutable_metadata_version": "metadata-v1",
        "immutable_metadata_sha256": METADATA_SHA256,
    }
    values.update(overrides)
    return IngestionWork(**values)


def _response(
    status: str,
    *,
    knowledge_base_id: str = "kb-test",
    data_source_id: str = "ds-test",
    source_uri: str | None = None,
) -> dict[str, Any]:
    source_uri = source_uri or _source_uri(_work())
    return {
        "documentDetails": [
            {
                "knowledgeBaseId": knowledge_base_id,
                "dataSourceId": data_source_id,
                "status": status,
                "identifier": {
                    "dataSourceType": "S3",
                    "s3": {"uri": source_uri},
                },
            }
        ]
    }


def _service(client: _FakeBedrockAgent, **settings: Any) -> DirectKnowledgeBaseDocumentService:
    return DirectKnowledgeBaseDocumentService(settings=_settings(**settings), client=client)


def _source_uri(work: IngestionWork) -> str:
    return f"s3://ai-agent-novamind-documents-357001292388-dev/{work.immutable_source_key}"


def test_direct_client_uses_bounded_timeouts_and_no_automatic_retries() -> None:
    calls: list[dict[str, Any]] = []

    class _Session:
        def client(self, _: str, **kwargs: Any) -> _FakeBedrockAgent:
            calls.append(kwargs)
            return _FakeBedrockAgent()

    create_direct_bedrock_agent_client(
        _settings(bedrock_connect_timeout_seconds=2, bedrock_read_timeout_seconds=9),
        session_factory=lambda **_: _Session(),
    )

    config = calls[0]["config"]
    assert calls[0]["region_name"] == "us-east-1"
    assert config.connect_timeout == 2
    assert config.read_timeout == 9
    assert config.retries["total_max_attempts"] == 1


def test_submits_one_schema_valid_s3_document_with_stable_token_and_sidecar_metadata() -> None:
    client = _FakeBedrockAgent()
    work = _work()
    service = _service(client)

    first = service.submit(work=work, worker_id="worker-a", now=NOW)
    second = service.submit(work=work, worker_id="worker-a", now=NOW)

    assert first.status is DirectDocumentStatus.PROCESSING
    assert second.status is DirectDocumentStatus.PROCESSING
    assert client.ingest_requests[0] == client.ingest_requests[1]
    request = client.ingest_requests[0]
    assert request["clientToken"] == work.client_token
    assert len(request["documents"]) == 1
    operation = (
        get_session().get_service_model("bedrock-agent").operation_model("IngestKnowledgeBaseDocuments")
    )
    validate_parameters(request, operation.input_shape)
    document = request["documents"][0]
    assert document["content"] == {
        "dataSourceType": "S3",
        "s3": {"s3Location": {"uri": _source_uri(work)}},
    }
    assert document["metadata"] == {
        "type": "S3_LOCATION",
        "s3Location": {
            "uri": f"{_source_uri(work)}.metadata.json",
            "bucketOwnerAccountId": "357001292388",
        },
    }


def test_exact_status_request_schema_and_indexed_result() -> None:
    client = _FakeBedrockAgent(status_response=_response("INDEXED"))
    work = _work()

    result = _service(client).get_status(work=work, worker_id="worker-a", now=NOW)

    assert result.confirmed_indexed
    assert result.evidence is not None
    assert result.evidence.document_id == DOCUMENT_ID
    operation = get_session().get_service_model("bedrock-agent").operation_model("GetKnowledgeBaseDocuments")
    validate_parameters(client.status_requests[0], operation.input_shape)


@pytest.mark.parametrize("status", ["PENDING", "STARTING", "IN_PROGRESS", "DELETING", "DELETE_IN_PROGRESS"])
def test_processing_statuses_do_not_authorize(status: str) -> None:
    result = _service(_FakeBedrockAgent(status_response=_response(status))).get_status(
        work=_work(), worker_id="worker-a", now=NOW
    )

    assert result.status is DirectDocumentStatus.PROCESSING
    assert not result.confirmed_indexed


@pytest.mark.parametrize("status", ["PARTIALLY_INDEXED", "METADATA_PARTIALLY_INDEXED"])
def test_partial_statuses_are_inaccessible(status: str) -> None:
    result = _service(_FakeBedrockAgent(status_response=_response(status))).get_status(
        work=_work(), worker_id="worker-a", now=NOW
    )

    assert result.status is DirectDocumentStatus.PARTIAL
    assert not result.confirmed_indexed


@pytest.mark.parametrize("status", ["FAILED", "METADATA_UPDATE_FAILED", "IGNORED"])
def test_terminal_failure_statuses_are_inaccessible(status: str) -> None:
    result = _service(_FakeBedrockAgent(status_response=_response(status))).get_status(
        work=_work(), worker_id="worker-a", now=NOW
    )

    assert result.status is DirectDocumentStatus.FAILED


def test_missing_unknown_and_mismatched_details_fail_closed() -> None:
    missing = _service(_FakeBedrockAgent(status_response=_response("NOT_FOUND"))).get_status(
        work=_work(), worker_id="worker-a", now=NOW
    )
    unknown = _service(_FakeBedrockAgent(status_response=_response("FUTURE_STATUS"))).get_status(
        work=_work(), worker_id="worker-a", now=NOW
    )
    wrong_document = _service(
        _FakeBedrockAgent(status_response=_response("INDEXED", source_uri="s3://other-bucket/other-key"))
    ).get_status(work=_work(), worker_id="worker-a", now=NOW)
    wrong_knowledge_base = _service(
        _FakeBedrockAgent(status_response=_response("INDEXED", knowledge_base_id="other-kb"))
    ).get_status(work=_work(), worker_id="worker-a", now=NOW)
    wrong_data_source = _service(
        _FakeBedrockAgent(status_response=_response("INDEXED", data_source_id="other-ds"))
    ).get_status(work=_work(), worker_id="worker-a", now=NOW)

    assert missing.status is DirectDocumentStatus.MISSING
    assert unknown.status is DirectDocumentStatus.UNKNOWN
    assert all(
        item.status is DirectDocumentStatus.INVALID_RESPONSE
        for item in (wrong_document, wrong_knowledge_base, wrong_data_source)
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_ProviderError("ThrottlingException"), DirectDocumentStatus.RETRYABLE_ERROR),
        (_ProviderError("ServiceUnavailableException"), DirectDocumentStatus.RETRYABLE_ERROR),
        (_ProviderError("ValidationException"), DirectDocumentStatus.FAILED),
        (TimeoutError(), DirectDocumentStatus.AMBIGUOUS),
    ],
)
def test_provider_errors_are_sanitized_and_do_not_authorize(
    error: Exception,
    expected: DirectDocumentStatus,
) -> None:
    result = _service(_FakeBedrockAgent(error=error)).submit(work=_work(), worker_id="worker-a", now=NOW)

    assert result.status is expected
    assert result.evidence is None
    assert result.provider_status is None


def test_invalid_or_expired_claim_and_incomplete_source_are_rejected_before_calls() -> None:
    client = _FakeBedrockAgent(status_response=_response("INDEXED"))
    service = _service(client)

    invalid_worker = service.get_status(work=_work(), worker_id="other-worker", now=NOW)
    expired = service.get_status(
        work=_work(lease_expires_at="2026-11-24T23:59:59Z"), worker_id="worker-a", now=NOW
    )
    incomplete_work = _work()
    object.__setattr__(incomplete_work, "immutable_metadata_version", None)
    incomplete = service.get_status(work=incomplete_work, worker_id="worker-a", now=NOW)

    assert all(
        item.status is DirectDocumentStatus.CLAIM_INVALID for item in (invalid_worker, expired, incomplete)
    )
    assert client.status_requests == []
