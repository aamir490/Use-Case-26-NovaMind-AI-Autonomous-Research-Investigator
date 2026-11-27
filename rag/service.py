"""Bedrock Knowledge Bases retrieval service with isolation and provenance checks."""

from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Any, Protocol

from config import SETTINGS, Settings
from rag.client import BedrockRetrieveClient, create_bedrock_agent_runtime_client
from rag.models import (
    MAX_TOTAL_METADATA_FILTERS,
    BedrockRetrievalRequest,
    CitationReference,
    KnowledgeDocument,
    RetrievalError,
    RetrievalQuery,
    RetrievalResultSet,
    RetrievalStatus,
    RetrievedPassage,
    SourceLocation,
    SourceMetadata,
    TrustedAccessContext,
)

if TYPE_CHECKING:
    from auth.models import AuthenticatedUser
    from ingestion.lifecycle import DocumentLifecycleRecord


MANDATORY_METADATA_KEYS = frozenset({"tenant_id", "owner_id", "document_status"})
MAX_METADATA_VALUE_CHARS = 1_000
_PRIVATE_RAG_METRIC_NAMESPACE = "NovaMindAI/Research"
_PRIVATE_RAG_METRIC_DIMENSIONS = [{"Name": "Service", "Value": "PrivateRAG"}]


class RagTelemetry(Protocol):
    """Fail-open, aggregate-only telemetry emitted after trusted execution."""

    def record_retrieval(
        self, *, successful: bool, latency_ms: float, authorized_chunk_count: int
    ) -> None: ...

    def record_research_result(
        self, *, citation_count: int, insufficient_evidence: bool
    ) -> None: ...


class NullRagTelemetry:
    """Safe default when a runtime has no telemetry publisher."""

    def record_retrieval(
        self, *, successful: bool, latency_ms: float, authorized_chunk_count: int
    ) -> None:
        return None

    def record_research_result(
        self, *, citation_count: int, insufficient_evidence: bool
    ) -> None:
        return None


class CloudWatchRagTelemetry:
    """Publish fixed, numeric private-RAG aggregates without request content."""

    def __init__(self, cloudwatch: Any) -> None:
        self._cloudwatch = cloudwatch

    def record_retrieval(
        self, *, successful: bool, latency_ms: float, authorized_chunk_count: int
    ) -> None:
        self._publish(
            (
                self._datum("RetrievalRequests", 1, "Count"),
                self._datum("RetrievalSuccesses", 1 if successful else 0, "Count"),
                self._datum("RetrievalFailures", 0 if successful else 1, "Count"),
                self._datum("RetrievalLatencyMilliseconds", latency_ms, "Milliseconds"),
                self._datum("AuthorizedChunks", authorized_chunk_count, "Count"),
            )
        )

    def record_research_result(
        self, *, citation_count: int, insufficient_evidence: bool
    ) -> None:
        self._publish(
            (
                self._datum("GeneratedCitations", citation_count, "Count"),
                self._datum(
                    "InsufficientEvidenceOutcomes",
                    1 if insufficient_evidence else 0,
                    "Count",
                ),
            )
        )

    @staticmethod
    def _datum(name: str, value: float | int, unit: str) -> dict[str, Any]:
        return {
            "MetricName": name,
            "Dimensions": _PRIVATE_RAG_METRIC_DIMENSIONS,
            "Unit": unit,
            "Value": max(0.0, float(value)),
        }

    def _publish(self, metric_data: tuple[dict[str, Any], ...]) -> None:
        try:
            self._cloudwatch.put_metric_data(
                Namespace=_PRIVATE_RAG_METRIC_NAMESPACE,
                MetricData=list(metric_data),
            )
        except Exception:
            # Monitoring must never change a research result or retry independently.
            return None


class BedrockRetrievalRequestBuilder:
    """Build a server-owned Bedrock request from an authenticated user."""

    def __init__(self, settings: Settings = SETTINGS) -> None:
        self._settings = settings

    def build(
        self,
        query: RetrievalQuery,
        user: AuthenticatedUser,
    ) -> BedrockRetrievalRequest:
        from auth.models import AuthenticatedUser, MembershipStatus, Permission

        if (
            not isinstance(user, AuthenticatedUser)
            or not user.principal.authenticated
            or user.membership.status is not MembershipStatus.ACTIVE
            or not user.permits(Permission.PRIVATE_RAG)
            or not isinstance(user.principal.access_context, TrustedAccessContext)
        ):
            raise ValueError("Private retrieval requires an authorized user.")
        if not isinstance(query, RetrievalQuery):
            raise ValueError("Retrieval query is invalid.")
        if any(key in MANDATORY_METADATA_KEYS for key in query.metadata_filters):
            raise ValueError("Security metadata filters are server controlled.")
        if type(self._settings.rag_max_results) is not int or not 1 <= self._settings.rag_max_results <= 20:
            raise ValueError("Retrieval result limits are invalid.")

        number_of_results = min(
            query.max_results or self._settings.rag_max_results,
            self._settings.rag_max_results,
        )
        context = user.principal.access_context
        filters = (
            ("tenant_id", context.tenant_id),
            ("owner_id", context.owner_id),
            ("document_status", "authorized"),
            *tuple(sorted(query.metadata_filters.items())),
        )
        return BedrockRetrievalRequest(
            knowledge_base_id=self._settings.knowledge_base_id,
            query_text=query.text,
            number_of_results=number_of_results,
            metadata_filters=filters,
            document_ids=query.document_ids,
        )


class KnowledgeBaseRetriever:
    """Retrieve only private documents matching a trusted server-side context."""

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        client: BedrockRetrieveClient | None = None,
        client_factory: Callable[[Settings], BedrockRetrieveClient] = create_bedrock_agent_runtime_client,
        lifecycle_lookup: Callable[[str], DocumentLifecycleRecord | None] | None = None,
        allow_legacy_context_compatibility: bool = False,
        telemetry: RagTelemetry | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._client_factory = client_factory
        self._lifecycle_lookup = lifecycle_lookup
        self._request_builder = BedrockRetrievalRequestBuilder(settings)
        self._allow_legacy_context_compatibility = allow_legacy_context_compatibility
        self._telemetry = telemetry or NullRagTelemetry()

    def validate_scope(self, document_ids, user):
        from ingestion.lifecycle import DocumentLifecycleRecord, require_retrieval_eligible
        try:
            if self._authenticated_context(user)[0] is not None:
                return False
            for doc_id in document_ids:
                record = self._lifecycle_lookup(doc_id)
                if not isinstance(record, DocumentLifecycleRecord) or record.document_id != doc_id:
                    return False
                require_retrieval_eligible(record, user)
            return True
        except Exception:
            return False

    def retrieve(
        self,
        query: RetrievalQuery,
        access_context: Any | None,
    ) -> RetrievalResultSet:
        """Retrieve, validate, and cite private knowledge-base passages."""
        from auth.models import AuthenticatedUser

        if isinstance(access_context, AuthenticatedUser):
            return self.retrieve_authenticated(query, access_context)

        if isinstance(query, RetrievalQuery) and query.document_ids:
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR, "authenticated_scope_required",
                "Document scope requires authenticated authorization.",
            )
        disabled = self._disabled_result()
        if disabled is not None:
            return disabled
        if isinstance(access_context, TrustedAccessContext) and not self._allow_legacy_context_compatibility:
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "authenticated_user_required",
                "Private knowledge retrieval requires authenticated authorization.",
            )

        authorization_error = self._validate_access_context(access_context)
        if authorization_error is not None:
            return authorization_error
        assert access_context is not None

        query_error = self._validate_query(query)
        if query_error is not None:
            return query_error

        payload = self._build_payload(query, access_context)
        try:
            client = self._client or self._client_factory(self._settings)
            response = client.retrieve(**payload)
        except Exception:
            return self._error_result(
                RetrievalStatus.RETRIEVAL_ERROR,
                "retrieval_unavailable",
                "Knowledge retrieval is currently unavailable.",
            )

        return self._parse_response(response, access_context)

    def _retrieve_authenticated_without_metrics(
        self,
        query: RetrievalQuery,
        user: AuthenticatedUser,
    ) -> RetrievalResultSet:
        """Retrieve only after permission and fresh lifecycle authorization."""
        disabled = self._disabled_result()
        if disabled is not None:
            return disabled

        authorization_error, access_context = self._authenticated_context(user)
        if authorization_error is not None:
            return authorization_error
        assert access_context is not None
        if not callable(self._lifecycle_lookup):
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "lifecycle_state_unavailable",
                "Document authorization is currently unavailable.",
            )

        query_error = self._validate_query(query)
        if query_error is not None:
            return query_error

        if query.document_ids and not self.validate_scope(query.document_ids, user):
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR, "document_scope_unavailable",
                "Requested document is unavailable.",
            )
        try:
            payload = self._request_builder.build(query, user).to_bedrock_payload()
        except ValueError:
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "invalid_retrieval_request",
                "Private knowledge retrieval request is invalid.",
            )
        try:
            client = self._client or self._client_factory(self._settings)
            response = client.retrieve(**payload)
        except Exception:
            return self._error_result(
                RetrievalStatus.RETRIEVAL_ERROR,
                "retrieval_unavailable",
                "Knowledge retrieval is currently unavailable.",
            )

        if query.document_ids:
            results = response.get("retrievalResults") if isinstance(response, dict) else None
            if isinstance(results, list):
                for item in results:
                    metadata = item.get("metadata") if isinstance(item, dict) else None
                    if not isinstance(metadata, dict) or metadata.get("document_id") not in query.document_ids:
                        return self._error_result(
                            RetrievalStatus.AUTHORIZATION_ERROR, "document_scope_violation",
                            "Unexpected document returned.",
                        )
        return self._parse_response(
            response,
            access_context,
            authoritative_user=user,
            lifecycle_lookup=self._lifecycle_lookup,
        )

    def retrieve_authenticated(
        self,
        query: RetrievalQuery,
        user: AuthenticatedUser,
    ) -> RetrievalResultSet:
        """Meter only authenticated retrieval attempts that pass local authorization."""
        disabled = self._disabled_result()
        if disabled is not None:
            return disabled
        authorization_error, _access_context = self._authenticated_context(user)
        if authorization_error is not None:
            return authorization_error
        if not callable(self._lifecycle_lookup):
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "lifecycle_state_unavailable",
                "Document authorization is currently unavailable.",
            )
        query_error = self._validate_query(query)
        if query_error is not None:
            return query_error
        try:
            self._request_builder.build(query, user)
        except ValueError:
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "invalid_retrieval_request",
                "Private knowledge retrieval request is invalid.",
            )

        started_at = monotonic()
        result = self._retrieve_authenticated_without_metrics(query, user)
        self._record_authenticated_retrieval(
            successful=result.status in {RetrievalStatus.SUCCESS, RetrievalStatus.EMPTY},
            started_at=started_at,
            authorized_chunk_count=len(result.passages),
        )
        return result

    def _record_authenticated_retrieval(
        self,
        *,
        successful: bool,
        started_at: float,
        authorized_chunk_count: int,
    ) -> None:
        """Never permit telemetry to affect authenticated retrieval."""
        try:
            self._telemetry.record_retrieval(
                successful=successful,
                latency_ms=(monotonic() - started_at) * 1_000,
                authorized_chunk_count=authorized_chunk_count,
            )
        except Exception:
            return None

    def _disabled_result(self) -> RetrievalResultSet | None:
        if not self._settings.rag_enabled:
            return self._error_result(
                RetrievalStatus.DISABLED,
                "rag_disabled",
                "Knowledge retrieval is disabled.",
            )
        if not self._settings.knowledge_base_id:
            return self._error_result(
                RetrievalStatus.CONFIGURATION_ERROR,
                "knowledge_base_not_configured",
                "Knowledge retrieval is not configured.",
            )
        return None

    def _validate_access_context(
        self,
        access_context: TrustedAccessContext | None,
    ) -> RetrievalResultSet | None:
        if not isinstance(access_context, TrustedAccessContext):
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "trusted_context_required",
                "Private knowledge retrieval requires authenticated authorization.",
            )
        return None

    def _validate_query(self, query: RetrievalQuery) -> RetrievalResultSet | None:
        if not isinstance(query, RetrievalQuery):
            return self._error_result(
                RetrievalStatus.RETRIEVAL_ERROR,
                "invalid_query",
                "The retrieval query is invalid.",
            )
        if len(query.text) > self._settings.rag_max_query_chars:
            return self._error_result(
                RetrievalStatus.RETRIEVAL_ERROR,
                "query_too_long",
                "The retrieval query exceeds the permitted length.",
            )
        if len(query.metadata_filters) + len(MANDATORY_METADATA_KEYS) > MAX_TOTAL_METADATA_FILTERS:
            return self._error_result(
                RetrievalStatus.RETRIEVAL_ERROR,
                "too_many_metadata_filters",
                "Too many retrieval metadata filters were supplied.",
            )
        for key, value in query.metadata_filters.items():
            if key in MANDATORY_METADATA_KEYS or not key.strip():
                return self._error_result(
                    RetrievalStatus.AUTHORIZATION_ERROR,
                    "protected_metadata_filter",
                    "Identity metadata filters are server controlled.",
                )
            if len(value) > MAX_METADATA_VALUE_CHARS:
                return self._error_result(
                    RetrievalStatus.RETRIEVAL_ERROR,
                    "metadata_filter_too_long",
                    "A retrieval metadata filter exceeds the permitted length.",
                )
        return None

    def _build_payload(
        self,
        query: RetrievalQuery,
        access_context: TrustedAccessContext,
    ) -> dict[str, Any]:
        number_of_results = min(
            query.max_results or self._settings.rag_max_results,
            self._settings.rag_max_results,
        )
        filters: list[dict[str, Any]] = [
            {
                "equals": {
                    "key": "tenant_id",
                    "value": access_context.tenant_id,
                }
            },
            {
                "equals": {
                    "key": "owner_id",
                    "value": access_context.owner_id,
                }
            },
        ]
        for key, value in sorted(query.metadata_filters.items()):
            filters.append({"equals": {"key": key, "value": value}})

        return {
            "knowledgeBaseId": self._settings.knowledge_base_id,
            "retrievalQuery": {"text": query.text},
            "retrievalConfiguration": {
                "vectorSearchConfiguration": {
                    "numberOfResults": number_of_results,
                    "filter": {"andAll": filters},
                }
            },
        }

    def _parse_response(
        self,
        response: Any,
        access_context: TrustedAccessContext,
        *,
        authoritative_user: AuthenticatedUser | None = None,
        lifecycle_lookup: Callable[[str], DocumentLifecycleRecord | None] | None = None,
    ) -> RetrievalResultSet:
        if not isinstance(response, dict):
            return self._error_result(
                RetrievalStatus.INVALID_RESPONSE,
                "invalid_retrieval_response",
                "Knowledge retrieval returned an invalid response.",
            )
        results = response.get("retrievalResults")
        if not isinstance(results, list):
            return self._error_result(
                RetrievalStatus.INVALID_RESPONSE,
                "invalid_retrieval_response",
                "Knowledge retrieval returned an invalid response.",
            )
        if not results:
            return RetrievalResultSet(status=RetrievalStatus.EMPTY)

        passages: list[RetrievedPassage] = []
        rejected_count = 0
        remaining_context = self._settings.rag_max_context_chars

        for index, item in enumerate(results[: self._settings.rag_max_results], start=1):
            if not self._is_valid_result_item(item):
                return self._error_result(
                    RetrievalStatus.INVALID_RESPONSE,
                    "invalid_retrieval_result",
                    "Knowledge retrieval returned an invalid result.",
                )
            parsed = self._parse_passage(
                item,
                index,
                access_context,
                remaining_context,
                authoritative_user=authoritative_user,
                lifecycle_lookup=lifecycle_lookup,
            )
            if parsed is None:
                rejected_count += 1
                continue
            passage = parsed
            passages.append(passage)
            remaining_context -= len(passage.text)
            if remaining_context <= 0:
                break

        if rejected_count:
            return self._error_result(
                RetrievalStatus.AUTHORIZATION_ERROR,
                "untrusted_source_metadata",
                "Knowledge retrieval returned a document outside the authorized scope.",
                rejected_result_count=rejected_count,
            )

        if not passages:
            return RetrievalResultSet(status=RetrievalStatus.EMPTY)

        citations = [self._citation_from_passage(passage) for passage in passages]
        context = "\n\n".join(passage.text for passage in passages)
        return RetrievalResultSet(
            status=RetrievalStatus.SUCCESS,
            passages=passages,
            citations=citations,
            context=context[: self._settings.rag_max_context_chars],
        )

    def _parse_passage(
        self,
        item: Any,
        index: int,
        access_context: TrustedAccessContext,
        remaining_context: int,
        *,
        authoritative_user: AuthenticatedUser | None = None,
        lifecycle_lookup: Callable[[str], DocumentLifecycleRecord | None] | None = None,
    ) -> RetrievedPassage | None:
        if not isinstance(item, dict) or remaining_context <= 0:
            return None
        content = item.get("content")
        metadata = item.get("metadata")
        location = item.get("location")
        if not isinstance(content, dict) or not isinstance(metadata, dict):
            return None
        text = content.get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        if authoritative_user is not None and not self._has_authorized_metadata(metadata):
            return None
        if (
            metadata.get("tenant_id") != access_context.tenant_id
            or metadata.get("owner_id") != access_context.owner_id
        ):
            return None

        document_id = self._string_or_none(metadata.get("document_id"))
        if authoritative_user is not None:
            if lifecycle_lookup is None or document_id is None:
                return None
            try:
                from ingestion.lifecycle import DocumentLifecycleRecord, require_retrieval_eligible

                record = lifecycle_lookup(document_id)
                if not isinstance(record, DocumentLifecycleRecord) or record.document_id != document_id:
                    return None
                require_retrieval_eligible(record, authoritative_user)
            except Exception:
                return None

        source_location = self._source_location(location, metadata)
        source_metadata = SourceMetadata(
            document_id=document_id,
            title=self._string_or_none(metadata.get("title")),
            tenant_id=self._string_or_none(metadata.get("tenant_id")),
            owner_id=self._string_or_none(metadata.get("owner_id")),
            document_status=self._string_or_none(metadata.get("document_status")),
            page_number=self._page_number(metadata.get("page_number")),
            attributes=metadata,
        )
        score = item.get("score")
        return RetrievedPassage(
            passage_id=f"retrieval-passage-{index}",
            text=text[:remaining_context],
            score=float(score) if isinstance(score, int | float) else None,
            document=KnowledgeDocument(
                document_id=source_metadata.document_id,
                title=source_metadata.title,
                source=source_location,
                metadata=source_metadata,
            ),
        )

    @staticmethod
    def _has_authorized_metadata(metadata: dict[str, Any]) -> bool:
        if any(
            not isinstance(metadata.get(key), str) or not metadata[key].strip()
            for key in MANDATORY_METADATA_KEYS
        ):
            return False
        return metadata["document_status"] == "authorized"

    @staticmethod
    def _authenticated_context(
        user: AuthenticatedUser,
    ) -> tuple[RetrievalResultSet | None, TrustedAccessContext | None]:
        from auth.models import AuthenticatedUser, MembershipStatus, Permission

        if (
            not isinstance(user, AuthenticatedUser)
            or not user.principal.authenticated
            or user.membership.status is not MembershipStatus.ACTIVE
            or not user.permits(Permission.PRIVATE_RAG)
        ):
            return (
                KnowledgeBaseRetriever._error_result(
                    RetrievalStatus.AUTHORIZATION_ERROR,
                    "private_rag_permission_required",
                    "Private knowledge retrieval requires authenticated authorization.",
                ),
                None,
            )
        context = user.principal.access_context
        if not isinstance(context, TrustedAccessContext):
            return (
                KnowledgeBaseRetriever._error_result(
                    RetrievalStatus.AUTHORIZATION_ERROR,
                    "trusted_context_required",
                    "Private knowledge retrieval requires authenticated authorization.",
                ),
                None,
            )
        return None, context

    @staticmethod
    def _is_valid_result_item(item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        content = item.get("content")
        metadata = item.get("metadata")
        return (
            isinstance(content, dict)
            and isinstance(content.get("text"), str)
            and bool(content["text"].strip())
            and isinstance(metadata, dict)
        )

    def _source_location(
        self,
        location: Any,
        metadata: dict[str, Any],
    ) -> SourceLocation:
        source_id = self._string_or_none(metadata.get("source_id"))
        if not isinstance(location, dict):
            return SourceLocation(source_id=source_id)

        location_type = location.get("type")
        location_value: Any = None
        uri_key: str | None = None
        if location_type == "S3":
            location_value = location.get("s3Location")
            uri_key = "uri"
        elif location_type == "WEB":
            location_value = location.get("webLocation")
            uri_key = "url"
        elif location_type is None and isinstance(location.get("s3Location"), dict):
            location_type = "S3"
            location_value = location["s3Location"]
            uri_key = "uri"
        elif location_type is None and isinstance(location.get("webLocation"), dict):
            location_type = "WEB"
            location_value = location["webLocation"]
            uri_key = "url"

        if not isinstance(location_type, str) or not location_type.strip():
            location_type = None
        uri = None
        if isinstance(location_value, dict) and uri_key is not None:
            uri = self._string_or_none(location_value.get(uri_key))
        return SourceLocation(
            source_type=location_type,
            uri=uri,
            source_id=source_id,
        )

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        return value if isinstance(value, str) and value.strip() else None

    @staticmethod
    def _page_number(value: Any) -> int | None:
        return value if isinstance(value, int) and value >= 1 else None

    @staticmethod
    def _citation_from_passage(passage: RetrievedPassage) -> CitationReference:
        return CitationReference(
            passage_id=passage.passage_id,
            document_id=passage.document.document_id,
            title=passage.document.title,
            uri=passage.document.source.uri,
            page_number=passage.document.metadata.page_number,
            score=passage.score,
        )

    @staticmethod
    def _error_result(
        status: RetrievalStatus,
        code: str,
        message: str,
        *,
        rejected_result_count: int = 0,
    ) -> RetrievalResultSet:
        return RetrievalResultSet(
            status=status,
            error=RetrievalError(code=code, message=message),
            rejected_result_count=rejected_result_count,
        )
