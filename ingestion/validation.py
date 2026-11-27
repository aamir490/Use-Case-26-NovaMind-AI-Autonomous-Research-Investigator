"""Conservative local validation for document bytes supplied to Phase 2B."""

from __future__ import annotations

import io
import unicodedata
import uuid
import zipfile
from pathlib import PurePath

from config import SETTINGS, Settings
from ingestion.models import DocumentFormat, ValidatedDocument


class DocumentValidationError(ValueError):
    """Safe validation failure; callers must not expose internal parsing details."""


FORMAT_CONTENT_TYPES = {
    DocumentFormat.PDF: frozenset({"application/pdf"}),
    DocumentFormat.DOCX: frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }
    ),
    DocumentFormat.TXT: frozenset({"text/plain"}),
    DocumentFormat.MARKDOWN: frozenset({"text/markdown", "text/plain"}),
}
CANONICAL_CONTENT_TYPES = {
    DocumentFormat.PDF: "application/pdf",
    DocumentFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    DocumentFormat.TXT: "text/plain",
    DocumentFormat.MARKDOWN: "text/markdown",
}
MAX_DOCX_MEMBERS = 200
MAX_DOCX_EXPANSION_MULTIPLIER = 4


class DocumentValidator:
    """Validate local document bytes without executing document content."""

    def __init__(self, settings: Settings = SETTINGS) -> None:
        self._settings = settings

    def validate(
        self,
        *,
        filename: str,
        content: bytes,
        declared_content_type: str | None = None,
        server_document_id: str | None = None,
    ) -> ValidatedDocument:
        normalized_filename = self._normalize_filename(filename)
        document_format = self._document_format(normalized_filename)
        self._validate_content_size(content)
        self._validate_declared_content_type(document_format, declared_content_type)
        self._validate_content(document_format, content)

        return ValidatedDocument(
            document_id=self._document_id(server_document_id),
            normalized_filename=normalized_filename,
            document_format=document_format,
            content=content,
            content_type=CANONICAL_CONTENT_TYPES[document_format],
            size_bytes=len(content),
        )

    @staticmethod
    def _document_id(server_document_id: str | None) -> str:
        if server_document_id is None:
            return str(uuid.uuid4())
        if (
            not isinstance(server_document_id, str)
            or not server_document_id.strip()
            or len(server_document_id) > 256
            or any(character in server_document_id for character in ("/", "\\", "\x00"))
        ):
            raise DocumentValidationError("Server document identifier is invalid.")
        return server_document_id

    def _normalize_filename(self, filename: str) -> str:
        if not isinstance(filename, str) or not filename.strip():
            raise DocumentValidationError("Document filename is invalid.")
        normalized = unicodedata.normalize("NFC", filename).strip()
        if (
            "\x00" in normalized
            or "/" in normalized
            or "\\" in normalized
            or normalized in {".", ".."}
            or ".." in PurePath(normalized).parts
        ):
            raise DocumentValidationError("Document filename is invalid.")
        if PurePath(normalized).name != normalized:
            raise DocumentValidationError("Document filename is invalid.")
        return normalized

    def _document_format(self, filename: str) -> DocumentFormat:
        suffix = PurePath(filename).suffix.lower().lstrip(".")
        try:
            document_format = DocumentFormat(suffix)
        except ValueError as exc:
            raise DocumentValidationError("Document format is not supported.") from exc
        if document_format.value not in {
            item.lower().lstrip(".") for item in self._settings.allowed_document_formats
        }:
            raise DocumentValidationError("Document format is not permitted.")
        return document_format

    def _validate_content_size(self, content: bytes) -> None:
        if not isinstance(content, bytes) or not content:
            raise DocumentValidationError("Document content is empty or invalid.")
        if len(content) > self._settings.max_document_bytes:
            raise DocumentValidationError("Document exceeds the permitted size.")

    @staticmethod
    def _validate_declared_content_type(
        document_format: DocumentFormat,
        declared_content_type: str | None,
    ) -> None:
        if declared_content_type is None:
            return
        normalized = declared_content_type.split(";", 1)[0].strip().lower()
        if normalized not in FORMAT_CONTENT_TYPES[document_format]:
            raise DocumentValidationError("Document content type does not match its extension.")

    def _validate_content(self, document_format: DocumentFormat, content: bytes) -> None:
        if document_format is DocumentFormat.PDF:
            if not content.startswith(b"%PDF-"):
                raise DocumentValidationError("Document content does not match PDF format.")
            return
        if document_format is DocumentFormat.DOCX:
            self._validate_docx(content)
            return
        try:
            decoded = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise DocumentValidationError("Text document is not valid UTF-8.") from exc
        if not decoded.strip():
            raise DocumentValidationError("Text document is empty.")

    def _validate_docx(self, content: bytes) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if len(members) > MAX_DOCX_MEMBERS:
                    raise DocumentValidationError("DOCX archive contains too many entries.")
                total_uncompressed = sum(member.file_size for member in members)
                if total_uncompressed > self._settings.max_document_bytes * MAX_DOCX_EXPANSION_MULTIPLIER:
                    raise DocumentValidationError("DOCX archive expands beyond the permitted size.")
                names = {member.filename for member in members}
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise DocumentValidationError("DOCX OOXML structure is invalid.")
                if any(
                    member.flag_bits & 0x1 or member.filename.lower().endswith("vbaproject.bin")
                    for member in members
                ):
                    raise DocumentValidationError("DOCX archive contains unsupported content.")
        except (OSError, zipfile.BadZipFile) as exc:
            raise DocumentValidationError("DOCX content is invalid.") from exc
