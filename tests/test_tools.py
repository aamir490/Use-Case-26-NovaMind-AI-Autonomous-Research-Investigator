from types import SimpleNamespace
from uuid import uuid4

import pytest

from config import Settings
from errors import ToolError
from research_state import ResearchJob, VerificationStatus
from tools import add_research_note, read_webpage, record_evidence_assessment
from url_safety import validate_public_url


def test_malformed_assessment_fails_closed() -> None:
    job = ResearchJob()
    note = job.add_note(source="https://source.example", finding="claim", evidence="evidence")

    result = record_evidence_assessment(job, note.note_id, "not-json")

    assert result["status"] == "unknown"
    assert job.get_note(note.note_id).verification_status is VerificationStatus.UNKNOWN


def test_missing_assessment_fails_closed() -> None:
    job = ResearchJob()
    note = job.add_note(source="https://source.example", finding="claim", evidence="evidence")

    result = record_evidence_assessment(job, note.note_id, None)

    assert result["status"] == "unknown"
    assert job.get_note(note.note_id).verification_status is VerificationStatus.UNKNOWN


def test_assessment_rejects_unknown_note_id() -> None:
    result = record_evidence_assessment(ResearchJob(), str(uuid4()), "{}")

    assert result["error"]["code"] == "note_not_found"


def test_note_tool_validates_and_preserves_provenance() -> None:
    job = ResearchJob()

    invalid = add_research_note(job, "", "claim", "evidence")
    saved = add_research_note(job, "https://source.example", "claim", "evidence")

    assert invalid["error"]["code"] == "invalid_tool_arguments"
    assert saved["note_id"] == job.notes()[0].note_id
    assert job.notes()[0].source == "https://source.example"


def test_private_and_malformed_urls_are_rejected_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ToolError):
        validate_public_url("http://127.0.0.1/admin", ("example.com",))
    with pytest.raises(ToolError):
        validate_public_url("ftp://example.com/file", ("example.com",))

    monkeypatch.setattr(
        "url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("10.1.2.3", 443))],
    )
    with pytest.raises(ToolError):
        validate_public_url("https://example.com", ("example.com",))


def test_webpage_fetch_is_disabled_without_making_a_request() -> None:
    called = False

    def never_called(**_: object) -> object:
        nonlocal called
        called = True
        raise AssertionError("network must not be called")

    result = read_webpage(
        "https://example.com",
        settings=Settings(enable_webpage_fetch=False),
        http_get=never_called,
    )

    assert result["error"]["code"] == "webpage_fetch_disabled"
    assert called is False


def test_redirect_and_response_size_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        enable_webpage_fetch=True,
        approved_research_hosts=("example.com",),
        max_webpage_bytes=10,
    )
    monkeypatch.setattr("tools.validate_public_url", lambda url, hosts: url)

    redirect = SimpleNamespace(
        status_code=302,
        headers={},
        raise_for_status=lambda: None,
        iter_content=lambda chunk_size: iter(()),
    )
    redirect_result = read_webpage(
        "https://example.com",
        settings=settings,
        http_get=lambda *args, **kwargs: redirect,
    )
    assert redirect_result["error"]["code"] == "unsafe_redirect"

    too_large = SimpleNamespace(
        status_code=200,
        headers={"Content-Type": "text/html", "Content-Length": "11"},
        raise_for_status=lambda: None,
        iter_content=lambda chunk_size: iter(()),
    )
    size_result = read_webpage(
        "https://example.com",
        settings=settings,
        http_get=lambda *args, **kwargs: too_large,
    )
    assert size_result["error"]["code"] == "response_too_large"
