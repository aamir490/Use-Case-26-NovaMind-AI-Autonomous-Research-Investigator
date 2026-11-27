"""Per-job, in-memory research state for the Phase 0 prototype."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import uuid4


class VerificationStatus(StrEnum):
    PENDING = "pending"
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    CONTRADICTORY = "contradictory"
    UNKNOWN = "unknown"


class JobStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class ResearchNote:
    note_id: str
    source: str
    finding: str
    evidence: str
    verification_status: VerificationStatus = VerificationStatus.PENDING
    verification_explanation: str | None = None
    verification_method: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "note_id": self.note_id,
            "source": self.source,
            "finding": self.finding,
            "evidence": self.evidence,
            "verification_status": self.verification_status.value,
            "verification_explanation": self.verification_explanation,
            "verification_method": self.verification_method,
        }


@dataclass(slots=True)
class ResearchJob:
    job_id: str = field(default_factory=lambda: str(uuid4()))
    status: JobStatus = JobStatus.ACTIVE
    _notes: dict[str, ResearchNote] = field(default_factory=dict, repr=False)

    def add_note(self, *, source: str, finding: str, evidence: str) -> ResearchNote:
        self._ensure_active()
        note = ResearchNote(
            note_id=str(uuid4()),
            source=source.strip(),
            finding=finding.strip(),
            evidence=evidence.strip(),
        )
        self._notes[note.note_id] = note
        return note

    def get_note(self, note_id: str) -> ResearchNote | None:
        return self._notes.get(note_id)

    def notes(self) -> list[ResearchNote]:
        return list(self._notes.values())

    def supported_notes(self) -> list[ResearchNote]:
        return [
            note for note in self._notes.values() if note.verification_status is VerificationStatus.SUPPORTED
        ]

    def set_verification(
        self,
        note_id: str,
        *,
        status: VerificationStatus,
        explanation: str,
        method: str,
    ) -> ResearchNote | None:
        note = self.get_note(note_id)
        if note is None:
            return None
        note.verification_status = status
        note.verification_explanation = explanation
        note.verification_method = method
        return note

    def complete(self) -> None:
        self._ensure_active()
        self.status = JobStatus.COMPLETED

    def fail(self) -> None:
        if self.status is JobStatus.ACTIVE:
            self.status = JobStatus.FAILED

    def cancel(self) -> None:
        if self.status is JobStatus.ACTIVE:
            self.status = JobStatus.CANCELLED

    def cleanup(self) -> None:
        """Clear temporary evidence after the caller has copied required results."""
        self._notes.clear()

    def _ensure_active(self) -> None:
        if self.status is not JobStatus.ACTIVE:
            raise RuntimeError("Research job is no longer active.")
