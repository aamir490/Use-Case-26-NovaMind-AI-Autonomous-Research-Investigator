"""Strict internal protocol shared by the Lambda bridge and AgentCore runtime."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from rag.agentic import AgenticRagResult, AgenticRagStatus, EvidenceItem
from rag.models import CitationReference


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AgentCoreInvocation(_StrictModel):
    """Only non-authoritative identity coordinates may cross the runtime boundary."""

    issuer: str = Field(..., min_length=1, max_length=2_048)
    subject: str = Field(..., min_length=1, max_length=256)
    question: str = Field(..., min_length=1, max_length=4_000)
    correlation_id: UUID

    @field_validator("correlation_id")
    @classmethod
    def require_random_correlation_id(cls, value: UUID) -> UUID:
        if value.version != 4:
            raise ValueError("correlation_id must be a UUIDv4 value")
        return value


class AgentCoreEvidence(_StrictModel):
    marker: str
    passage_id: str
    text: str
    document_id: str | None = None
    title: str | None = None
    source_location: str | None = None
    page_number: int | None = None
    score: float | None = None


class AgentCoreCitation(_StrictModel):
    passage_id: str
    document_id: str | None = None
    title: str | None = None
    uri: str | None = None
    page_number: int | None = None
    score: float | None = None


class AgentCoreResult(_StrictModel):
    status: AgenticRagStatus
    question: str
    answer: str = ""
    evidence: tuple[AgentCoreEvidence, ...] = ()
    citations: tuple[AgentCoreCitation, ...] = ()
    invalid_citation_markers: tuple[str, ...] = ()
    unresolved_claims: tuple[str, ...] = ()
    error_code: str | None = None

    @classmethod
    def from_result(cls, result: AgenticRagResult) -> AgentCoreResult:
        return cls(
            status=result.status,
            question=result.question,
            answer=result.answer,
            evidence=tuple(
                AgentCoreEvidence(
                    marker=item.marker,
                    passage_id=item.passage_id,
                    text=item.text,
                    document_id=item.document_id,
                    title=item.title,
                    source_location=item.source_location,
                    page_number=item.page_number,
                    score=item.score,
                )
                for item in result.evidence
            ),
            citations=tuple(
                AgentCoreCitation(
                    passage_id=item.passage_id,
                    document_id=item.document_id,
                    title=item.title,
                    uri=item.uri,
                    page_number=item.page_number,
                    score=item.score,
                )
                for item in result.citations
            ),
            invalid_citation_markers=result.invalid_citation_markers,
            unresolved_claims=result.unresolved_claims,
            error_code=result.error_code,
        )

    def to_result(self) -> AgenticRagResult:
        return AgenticRagResult(
            status=self.status,
            question=self.question,
            answer=self.answer,
            evidence=tuple(
                EvidenceItem(
                    marker=item.marker,
                    passage_id=item.passage_id,
                    text=item.text,
                    document_id=item.document_id,
                    title=item.title,
                    source_location=item.source_location,
                    page_number=item.page_number,
                    score=item.score,
                )
                for item in self.evidence
            ),
            citations=tuple(
                CitationReference(
                    passage_id=item.passage_id,
                    document_id=item.document_id,
                    title=item.title,
                    uri=item.uri,
                    page_number=item.page_number,
                    score=item.score,
                )
                for item in self.citations
            ),
            invalid_citation_markers=self.invalid_citation_markers,
            unresolved_claims=self.unresolved_claims,
            error_code=self.error_code,
        )
