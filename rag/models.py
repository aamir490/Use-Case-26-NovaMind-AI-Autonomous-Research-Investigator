"""Typed, provider-neutral contracts for Phase 2A Knowledge Base retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictRagModel(BaseModel):
    """Reject unrecognized fields at all RAG trust boundaries."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RetrievalStatus(StrEnum):
    SUCCESS = "success"
    EMPTY = "empty"
    DISABLED = "disabled"
    CONFIGURATION_ERROR = "configuration_error"
    AUTHORIZATION_ERROR = "authorization_error"
    RETRIEVAL_ERROR = "retrieval_error"
    INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True, slots=True)
class TrustedAccessContext:
    """Server-derived private-document scope; never deserialize from a client."""

    tenant_id: str
    principal_id: str
    owner_id: str

    def __post_init__(self) -> None:
        if not all(
            isinstance(value, str) and value.strip()
            for value in (self.tenant_id, self.principal_id, self.owner_id)
        ):
            raise ValueError("Trusted retrieval context requires non-empty ownership values.")


MAX_TOTAL_METADATA_FILTERS = 5


def validate_document_ids(ids):
    if not isinstance(ids, tuple) or len(ids) > 5:
        raise ValueError("Invalid document scope.")
    for value in ids:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError("Invalid document identifier.")
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate document identifier.")
    return ids



@dataclass(frozen=True, slots=True)
class BedrockRetrievalRequest:
    """Validated server-built request for the Bedrock Retrieve operation."""

    knowledge_base_id: str
    query_text: str
    number_of_results: int
    metadata_filters: tuple[tuple[str, str], ...]
    document_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.knowledge_base_id, str)
            or not self.knowledge_base_id.strip()
            or not isinstance(self.query_text, str)
            or not self.query_text.strip()
            or type(self.number_of_results) is not int
            or not 1 <= self.number_of_results <= 20
            or not isinstance(self.metadata_filters, tuple)
            or not self.metadata_filters
            or len(self.metadata_filters) > MAX_TOTAL_METADATA_FILTERS
            or any(
                not isinstance(item, tuple)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not item[0].strip()
                or not isinstance(item[1], str)
                or not item[1].strip()
                for item in self.metadata_filters
            )
        ):
            raise ValueError("Bedrock retrieval request is invalid.")
        validate_document_ids(self.document_ids)
        if self.document_ids and (
            len(self.metadata_filters) + 1 > MAX_TOTAL_METADATA_FILTERS
            or "document_id" in dict(self.metadata_filters)
        ):
            raise ValueError("Conflicting document scope.")
        keys = {item[0] for item in self.metadata_filters}
        if len(keys) != len(self.metadata_filters) or not {
            "tenant_id",
            "owner_id",
            "document_status",
        }.issubset(keys):
            raise ValueError("Bedrock retrieval security filters are incomplete.")
        if dict(self.metadata_filters)["document_status"] != "authorized":
            raise ValueError("Bedrock retrieval requires authorized document status.")

    def to_bedrock_payload(self) -> dict[str, Any]:
        scope = [{"equals": {"key": "document_id", "value": value}}
                 for value in self.document_ids]
        if len(scope) > 1:
            scope = [{"orAll": scope}]
        return {
            "knowledgeBaseId": self.knowledge_base_id,
            "retrievalQuery": {"text": self.query_text},
            "retrievalConfiguration": {
                "vectorSearchConfiguration": {
                    "numberOfResults": self.number_of_results,
                    "filter": {
                        "andAll": [
                            {"equals": {"key": key, "value": value}} for key, value in self.metadata_filters
                        ] + scope
                    },
                }
            },
        }


class RetrievalQuery(StrictRagModel):
    text: str = Field(..., min_length=1)
    max_results: int | None = Field(None, ge=1, le=20)
    metadata_filters: dict[str, str] = Field(default_factory=dict)
    document_ids: tuple[str, ...] = Field(default=(), max_length=5)

    @field_validator("document_ids")
    @classmethod
    def document_scope_is_valid(cls, value):
        return validate_document_ids(value)

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("query text must not be blank")
        return value


class SourceLocation(StrictRagModel):
    source_type: str | None = None
    uri: str | None = None
    source_id: str | None = None


class SourceMetadata(StrictRagModel):
    document_id: str | None = None
    title: str | None = None
    tenant_id: str | None = None
    owner_id: str | None = None
    document_status: str | None = None
    page_number: int | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class KnowledgeDocument(StrictRagModel):
    document_id: str | None = None
    title: str | None = None
    source: SourceLocation
    metadata: SourceMetadata


class RetrievedPassage(StrictRagModel):
    passage_id: str
    text: str
    score: float | None = None
    document: KnowledgeDocument


class CitationReference(StrictRagModel):
    """Citation anchored to one returned passage rather than generated content."""

    passage_id: str
    document_id: str | None = None
    title: str | None = None
    uri: str | None = None
    page_number: int | None = None
    score: float | None = None


class RetrievalError(StrictRagModel):
    code: str
    message: str


class RetrievalResultSet(StrictRagModel):
    status: RetrievalStatus
    passages: list[RetrievedPassage] = Field(default_factory=list)
    citations: list[CitationReference] = Field(default_factory=list)
    context: str = ""
    error: RetrievalError | None = None
    rejected_result_count: int = Field(default=0, ge=0)
