from __future__ import annotations

from typing import Any

import pytest

from auth.models import AuthenticatedUser, Role, TenantMembership, VerifiedIdentity
from config import Settings
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from rag.agentic import VerifiedPrincipal
from rag.models import (
    BedrockRetrievalRequest,
    RetrievalQuery,
    RetrievalStatus,
    TrustedAccessContext,
)
from rag.service import KnowledgeBaseRetriever


class FakeRetrieveClient:
    def __init__(
        self,
        response: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response or {"retrievalResults": []}
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def retrieve(self, **payload: Any) -> dict[str, Any]:
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.response


def _settings(**overrides: Any) -> Settings:
    values = {
        "rag_enabled": True,
        "knowledge_base_id": "kb-test",
        "rag_max_results": 5,
        "rag_max_query_chars": 100,
        "rag_max_context_chars": 100,
    }
    values.update(overrides)
    return Settings(**values)


def _context() -> TrustedAccessContext:
    return TrustedAccessContext(
        tenant_id="tenant-a",
        principal_id="user-a",
        owner_id="user-a",
    )


def _user(
    *,
    tenant_id: str = "tenant-a",
    owner_id: str = "user-a",
    roles: frozenset[Role] = frozenset({Role.USER}),
) -> AuthenticatedUser:
    context = TrustedAccessContext(
        tenant_id=tenant_id,
        principal_id="user-a",
        owner_id=owner_id,
    )
    issuer = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TestPool"
    return AuthenticatedUser(
        identity=VerifiedIdentity(
            subject="user-a",
            issuer=issuer,
            client_id="test-client",
            roles=roles,
        ),
        principal=VerifiedPrincipal(
            access_context=context,
            authenticated=True,
            issuer=issuer,
        ),
        membership=TenantMembership(
            tenant_id=tenant_id,
            owner_id=owner_id,
            subject="user-a",
            issuer=issuer,
            tenant_scopes=frozenset({tenant_id}),
        ),
    )


def _lifecycle_record(
    state: DocumentLifecycleState = DocumentLifecycleState.AUTHORIZED,
) -> DocumentLifecycleRecord:
    cleanup_confirmed = state is DocumentLifecycleState.DELETED
    return DocumentLifecycleRecord(
        document_id="document-1",
        tenant_id="tenant-a",
        owner_id="user-a",
        state=state,
        version=1,
        source_deleted=cleanup_confirmed,
        metadata_deleted=cleanup_confirmed,
        vectors_synchronized=cleanup_confirmed,
        retrieval_absence_confirmed=cleanup_confirmed,
    )


def _result(
    *,
    text: str = "Retrieved source content.",
    tenant_id: str = "tenant-a",
    owner_id: str = "user-a",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source_metadata = {
        "document_id": "document-1",
        "title": "Trusted document",
        "tenant_id": tenant_id,
        "owner_id": owner_id,
        "page_number": 4,
        "source_id": "source-1",
    }
    if metadata:
        source_metadata.update(metadata)
    return {
        "content": {"text": text},
        "metadata": source_metadata,
        "location": {
            "type": "S3",
            "s3Location": {"uri": "s3://private-bucket/document-1.txt"},
        },
        "score": 0.91,
    }


def _authorized_result(**overrides: Any) -> dict[str, Any]:
    return _result(metadata={"document_status": "authorized", **overrides})


def test_rag_is_disabled_by_default_without_client_use() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=Settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.DISABLED
    assert result.error is not None
    assert result.error.code == "rag_disabled"
    assert client.calls == []


def test_missing_knowledge_base_id_fails_closed() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=Settings(rag_enabled=True),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.CONFIGURATION_ERROR
    assert result.error is not None
    assert result.error.code == "knowledge_base_not_configured"
    assert client.calls == []


def test_retrieval_query_length_is_bounded_before_aws_call() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(rag_max_query_chars=5),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="too long"), _context())

    assert result.error is not None
    assert result.error.code == "query_too_long"
    assert client.calls == []


def test_retrieve_payload_combines_trusted_and_metadata_filters() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    retriever.retrieve(
        RetrievalQuery(
            text="question",
            max_results=3,
            metadata_filters={"classification": "internal"},
        ),
        _context(),
    )

    payload = client.calls[0]
    assert payload["knowledgeBaseId"] == "kb-test"
    assert payload["retrievalQuery"] == {"text": "question"}
    configuration = payload["retrievalConfiguration"]["vectorSearchConfiguration"]
    assert configuration["numberOfResults"] == 3
    assert configuration["filter"] == {
        "andAll": [
            {"equals": {"key": "tenant_id", "value": "tenant-a"}},
            {"equals": {"key": "owner_id", "value": "user-a"}},
            {"equals": {"key": "classification", "value": "internal"}},
        ]
    }


def test_identity_metadata_filters_cannot_be_client_controlled() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(
        RetrievalQuery(
            text="question",
            metadata_filters={"tenant_id": "tenant-b"},
        ),
        _context(),
    )

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "protected_metadata_filter"
    assert client.calls == []


def test_private_retrieval_requires_trusted_context() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), None)

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "trusted_context_required"
    assert client.calls == []


def test_legacy_trusted_context_retrieval_is_disabled_by_default() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(settings=_settings(), client=client)

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "authenticated_user_required"
    assert client.calls == []


def test_cross_tenant_result_is_rejected_without_content_exposure() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_result(tenant_id="tenant-b")]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []
    assert result.context == ""
    assert result.rejected_result_count == 1


def test_cross_user_result_is_rejected_without_content_exposure() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_result(owner_id="user-b")]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []
    assert result.context == ""


def test_citations_reference_actual_retrieved_passages() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.SUCCESS
    assert len(result.passages) == 1
    assert len(result.citations) == 1
    assert result.citations[0].passage_id == result.passages[0].passage_id
    assert result.citations[0].document_id == "document-1"
    assert result.citations[0].uri == "s3://private-bucket/document-1.txt"


def test_missing_optional_source_metadata_is_not_invented() -> None:
    metadata = {
        "document_id": "document-1",
        "tenant_id": "tenant-a",
        "owner_id": "user-a",
        "title": None,
        "page_number": None,
    }
    client = FakeRetrieveClient(
        {
            "retrievalResults": [
                _result(
                    metadata=metadata,
                )
            ]
        }
    )
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.SUCCESS
    assert result.citations[0].title is None
    assert result.citations[0].page_number is None


def test_invalid_retrieval_response_is_sanitized() -> None:
    client = FakeRetrieveClient({"retrievalResults": [{"metadata": {}}]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.INVALID_RESPONSE
    assert result.error is not None
    assert result.error.code == "invalid_retrieval_result"


def test_empty_retrieval_response_is_not_an_error() -> None:
    client = FakeRetrieveClient({"retrievalResults": []})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.EMPTY
    assert result.passages == []
    assert result.citations == []


def test_client_failure_is_sanitized() -> None:
    client = FakeRetrieveClient(error=RuntimeError("credential detail"))
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _context())

    assert result.status is RetrievalStatus.RETRIEVAL_ERROR
    assert result.error is not None
    assert result.error.code == "retrieval_unavailable"
    assert "credential" not in result.error.message.lower()


def test_result_count_and_context_size_are_bounded() -> None:
    client = FakeRetrieveClient(
        {
            "retrievalResults": [
                _result(text="a" * 80),
                _result(text="b" * 80),
                _result(text="c" * 80),
            ]
        }
    )
    retriever = KnowledgeBaseRetriever(
        settings=_settings(
            rag_max_results=2,
            rag_max_context_chars=100,
        ),
        client=client,
        allow_legacy_context_compatibility=True,
    )

    result = retriever.retrieve(RetrievalQuery(text="question", max_results=20), _context())

    assert result.status is RetrievalStatus.SUCCESS
    assert len(result.passages) == 2
    assert len(result.context) <= 100


def test_import_and_construction_do_not_call_aws() -> None:
    factory_calls = 0

    def client_factory(_: Settings) -> Any:
        nonlocal factory_calls
        factory_calls += 1
        return FakeRetrieveClient()

    KnowledgeBaseRetriever(settings=_settings(), client_factory=client_factory)

    assert factory_calls == 0


def test_phase_one_imports_remain_available_without_rag_configuration() -> None:
    import main

    assert main.app is not None


def test_authenticated_retrieval_builds_typed_bedrock_request_with_security_filters() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(
        RetrievalQuery(text="question", max_results=3),
        _user(),
    )

    assert result.status is RetrievalStatus.SUCCESS
    payload = client.calls[0]
    assert payload["knowledgeBaseId"] == "kb-test"
    assert payload["retrievalQuery"] == {"text": "question"}
    configuration = payload["retrievalConfiguration"]["vectorSearchConfiguration"]
    assert configuration["numberOfResults"] == 3
    assert configuration["filter"] == {
        "andAll": [
            {"equals": {"key": "tenant_id", "value": "tenant-a"}},
            {"equals": {"key": "owner_id", "value": "user-a"}},
            {"equals": {"key": "document_status", "value": "authorized"}},
        ]
    }


def test_authenticated_retrieval_allows_two_optional_filters_with_five_total() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(
        RetrievalQuery(
            text="question",
            metadata_filters={"classification": "internal", "department": "research"},
        ),
        _user(),
    )

    assert result.status is RetrievalStatus.SUCCESS
    filters = client.calls[0]["retrievalConfiguration"]["vectorSearchConfiguration"]["filter"]["andAll"]
    assert len(filters) == 5


def test_authenticated_retrieval_rejects_three_optional_filters_before_client_call() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(
        RetrievalQuery(
            text="question",
            metadata_filters={
                "classification": "internal",
                "department": "research",
                "region": "us-east-1",
            },
        ),
        _user(),
    )

    assert result.status is RetrievalStatus.RETRIEVAL_ERROR
    assert result.error is not None
    assert result.error.code == "too_many_metadata_filters"
    assert client.calls == []


@pytest.mark.parametrize("status", ["pending", "indexing", "revoked", "deleted", "Authorized"])
def test_typed_bedrock_request_rejects_unauthorized_status_filter(status: str) -> None:
    with pytest.raises(ValueError):
        BedrockRetrievalRequest(
            knowledge_base_id="kb-test",
            query_text="question",
            number_of_results=5,
            metadata_filters=(
                ("tenant_id", "tenant-a"),
                ("owner_id", "user-a"),
                ("document_status", status),
            ),
        )


def test_typed_bedrock_request_rejects_more_than_five_total_filters() -> None:
    with pytest.raises(ValueError):
        BedrockRetrievalRequest(
            knowledge_base_id="kb-test",
            query_text="question",
            number_of_results=5,
            metadata_filters=(
                ("tenant_id", "tenant-a"),
                ("owner_id", "user-a"),
                ("document_status", "authorized"),
                ("classification", "internal"),
                ("department", "research"),
                ("region", "us-east-1"),
            ),
        )


@pytest.mark.parametrize("key", ["tenant_id", "owner_id", "document_status"])
def test_authenticated_retrieval_rejects_client_security_filter_override(key: str) -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(
        RetrievalQuery(text="question", metadata_filters={key: "attacker-value"}),
        _user(),
    )

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "protected_metadata_filter"
    assert client.calls == []


def test_authenticated_retrieval_requires_private_rag_permission() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(
        RetrievalQuery(text="question"),
        _user(roles=frozenset()),
    )

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "private_rag_permission_required"
    assert client.calls == []


def test_authenticated_retrieval_rejects_invalid_query_before_client_call() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve("not-a-retrieval-query", _user())

    assert result.status is RetrievalStatus.RETRIEVAL_ERROR
    assert result.error is not None
    assert result.error.code == "invalid_query"
    assert client.calls == []


def test_authenticated_retrieval_rejects_missing_required_document_metadata() -> None:
    client = FakeRetrieveClient(
        {"retrievalResults": [_result(metadata={"document_status": "authorized", "document_id": ""})]}
    )
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []
    assert result.context == ""


@pytest.mark.parametrize(
    "tenant_id, owner_id",
    [("tenant-b", "user-a"), ("tenant-a", "user-b")],
)
def test_authenticated_retrieval_rejects_cross_scope_passages(
    tenant_id: str,
    owner_id: str,
) -> None:
    client = FakeRetrieveClient(
        {
            "retrievalResults": [
                _result(
                    tenant_id=tenant_id,
                    owner_id=owner_id,
                    metadata={"document_status": "authorized"},
                )
            ]
        }
    )
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []
    assert result.context == ""


@pytest.mark.parametrize(
    "state",
    [
        DocumentLifecycleState.CREATED,
        DocumentLifecycleState.INGESTION_PENDING,
        DocumentLifecycleState.INDEXING,
        DocumentLifecycleState.INGESTION_FAILED,
        DocumentLifecycleState.REVOKED,
        DocumentLifecycleState.DELETION_PENDING,
        DocumentLifecycleState.DELETED,
    ],
)
def test_authenticated_retrieval_requires_authorized_lifecycle_state(
    state: DocumentLifecycleState,
) -> None:
    client = FakeRetrieveClient({"retrievalResults": [_authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(state),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []
    assert result.context == ""


def test_authenticated_retrieval_rejects_unknown_document() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: None,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.passages == []


def test_authenticated_retrieval_handles_malformed_response_without_content() -> None:
    client = FakeRetrieveClient({"retrievalResults": [{"metadata": {}}]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.INVALID_RESPONSE
    assert result.passages == []
    assert result.context == ""


def test_authenticated_retrieval_sanitizes_client_exception() -> None:
    client = FakeRetrieveClient(error=RuntimeError("credential detail"))
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.RETRIEVAL_ERROR
    assert result.error is not None
    assert result.error.code == "retrieval_unavailable"
    assert "credential" not in result.error.message.lower()


def test_authenticated_retrieval_preserves_source_attribution() -> None:
    client = FakeRetrieveClient({"retrievalResults": [_authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.SUCCESS
    assert result.passages[0].document.document_id == "document-1"
    assert result.passages[0].document.metadata.document_status == "authorized"
    assert result.citations[0].document_id == "document-1"
    assert result.citations[0].uri == "s3://private-bucket/document-1.txt"


def test_authenticated_retrieval_parses_web_source_location() -> None:
    item = _authorized_result()
    item["location"] = {"type": "WEB", "webLocation": {"url": "https://example.test/report"}}
    client = FakeRetrieveClient({"retrievalResults": [item]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.SUCCESS
    assert result.passages[0].document.source.source_type == "WEB"
    assert result.passages[0].document.source.uri == "https://example.test/report"
    assert result.citations[0].uri == "https://example.test/report"


def test_malformed_source_location_does_not_fabricate_uri() -> None:
    item = _authorized_result()
    item["location"] = {"type": "S3", "s3Location": {"url": "not-an-s3-uri"}}
    client = FakeRetrieveClient({"retrievalResults": [item]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lambda _: _lifecycle_record(),
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.SUCCESS
    assert result.passages[0].document.source.uri is None
    assert result.citations[0].uri is None


def test_authenticated_retrieval_uses_fresh_lifecycle_lookup() -> None:
    lookup_ids: list[str] = []

    def lifecycle_lookup(document_id: str) -> DocumentLifecycleRecord:
        lookup_ids.append(document_id)
        return _lifecycle_record()

    client = FakeRetrieveClient({"retrievalResults": [_authorized_result(), _authorized_result()]})
    retriever = KnowledgeBaseRetriever(
        settings=_settings(),
        client=client,
        lifecycle_lookup=lifecycle_lookup,
    )

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.SUCCESS
    assert lookup_ids == ["document-1", "document-1"]


def test_authenticated_retrieval_fails_closed_without_lifecycle_lookup() -> None:
    client = FakeRetrieveClient()
    retriever = KnowledgeBaseRetriever(settings=_settings(), client=client)

    result = retriever.retrieve(RetrievalQuery(text="question"), _user())

    assert result.status is RetrievalStatus.AUTHORIZATION_ERROR
    assert result.error is not None
    assert result.error.code == "lifecycle_state_unavailable"
    assert client.calls == []
