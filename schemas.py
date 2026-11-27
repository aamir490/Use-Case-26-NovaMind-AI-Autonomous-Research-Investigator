from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from research_state import VerificationStatus


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ChatRequest(StrictModel):
    message: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="User research topic or prompt.",
    )

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("message must not be blank")
        return value


class ChatResponse(StrictModel):
    response: str = Field(..., description="Final markdown research report.")
    job_id: str | None = Field(None, description="Opaque research job identifier.")


class ResearchQuery(StrictModel):
    topic: str = Field(..., min_length=1, max_length=500)

    @field_validator("topic")
    @classmethod
    def topic_must_not_be_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("topic must not be blank")
        return value


class SearchWebArguments(StrictModel):
    query: str = Field(..., min_length=1, max_length=500)
    max_results: int = Field(default=5, ge=1, le=10)


class ReadWebpageArguments(StrictModel):
    url: str = Field(..., min_length=1, max_length=2_048)


class AddResearchNoteArguments(StrictModel):
    source: str = Field(..., min_length=1, max_length=2_048)
    finding: str = Field(..., min_length=1, max_length=2_000)
    evidence: str = Field(..., min_length=1, max_length=6_000)


class VerifyFindingArguments(StrictModel):
    note_id: UUID


class EvidenceVerdict(StrictModel):
    status: VerificationStatus
    explanation: str = Field(..., min_length=1, max_length=1_000)


class StreamEvent(StrictModel):
    type: str = Field(..., description="Type of event emitted during execution.")
    message: str | None = Field(
        None,
        max_length=500,
        description="Human-readable event message.",
    )
    tool: str | None = Field(None, max_length=100, description="Executed tool identifier.")
    step: int | None = Field(None, ge=1, description="Current agent iteration step.")
    plan: str | None = Field(
        None,
        max_length=2_000,
        description="Strategic research plan.",
    )
    report: str | None = Field(None, description="Generated final markdown report.")
    code: str | None = Field(None, max_length=100, description="Sanitized error code.")
    details: dict[str, Any] | None = Field(
        None,
        description="Non-sensitive execution metadata.",
    )
