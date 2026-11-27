"""Typed models for secure document validation, storage, and ingestion jobs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class DocumentFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MARKDOWN = "md"


class IngestionStatus(StrEnum):
    SUCCESS = "success"
    DISABLED = "disabled"
    CONFIGURATION_ERROR = "configuration_error"
    AUTHORIZATION_ERROR = "authorization_error"
    VALIDATION_ERROR = "validation_error"
    STORAGE_ERROR = "storage_error"
    JOB_ERROR = "job_error"
    INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True, slots=True)
class ValidatedDocument:
    document_id: str
    normalized_filename: str
    document_format: DocumentFormat
    content: bytes
    content_type: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class StoredDocument:
    document_id: str
    document_key: str
    metadata_key: str


@dataclass(frozen=True, slots=True)
class IngestionError:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class IngestionResult:
    status: IngestionStatus
    document: StoredDocument | None = None
    job: IngestionJob | None = None
    error: IngestionError | None = None


@dataclass(frozen=True, slots=True)
class IngestionJob:
    job_id: str
    status: str
    statistics: dict[str, Any]
