"""Bounded research tools and evidence assessment for the local prototype."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import requests
from bs4 import BeautifulSoup
from pydantic import ValidationError

from config import SETTINGS, Settings
from errors import ToolError
from research_state import ResearchJob, VerificationStatus
from schemas import (
    AddResearchNoteArguments,
    EvidenceVerdict,
    ReadWebpageArguments,
    SearchWebArguments,
    VerifyFindingArguments,
)
from url_safety import validate_public_url

DUCKDUCKGO_HTML_URL = "https://html.duckduckgo.com/html/"
USER_AGENT = "NovaMind-Research/0.1"


def _tool_error(
    code: str,
    message: str = "Research tool could not complete.",
) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _validation_error(_: ValidationError) -> dict[str, Any]:
    return _tool_error("invalid_tool_arguments", "Tool arguments are invalid.")


def search_web(
    query: str,
    max_results: int = 5,
    *,
    settings: Settings = SETTINGS,
    http_get: Callable[..., Any] = requests.get,
) -> list[dict[str, str]] | dict[str, Any]:
    """Search a fixed public endpoint with bounded input/output."""
    try:
        arguments = SearchWebArguments(query=query, max_results=max_results)
    except ValidationError as exc:
        return _validation_error(exc)

    limit = min(arguments.max_results, settings.max_search_results)
    try:
        response = http_get(
            DUCKDUCKGO_HTML_URL,
            params={"q": arguments.query},
            headers={"User-Agent": USER_AGENT},
            timeout=(
                settings.connect_timeout_seconds,
                settings.read_timeout_seconds,
            ),
        )
        response.raise_for_status()
    except requests.exceptions.RequestException:
        return _tool_error("search_unavailable", "Search is currently unavailable.")

    soup = BeautifulSoup(response.text, "html.parser")
    results: list[dict[str, str]] = []
    for result in soup.select(".result")[:limit]:
        link = result.select_one(".result__a")
        if not link:
            continue
        title = result.select_one(".result__title")
        snippet = result.select_one(".result__snippet")
        results.append(
            {
                "title": (title.get_text(" ", strip=True) if title else "")[:512],
                "url": str(link.get("href", ""))[:2_048],
                "snippet": (snippet.get_text(" ", strip=True) if snippet else "")[:1_000],
            }
        )
    return results


def read_webpage(
    url: str,
    *,
    settings: Settings = SETTINGS,
    http_get: Callable[..., Any] = requests.get,
) -> str | dict[str, Any]:
    """Fetch approved HTML/text only. Disabled by default pending controlled egress."""
    if not settings.enable_webpage_fetch:
        return _tool_error(
            "webpage_fetch_disabled",
            "Webpage retrieval is disabled by policy.",
        )

    try:
        arguments = ReadWebpageArguments(url=url)
        safe_url = validate_public_url(
            arguments.url,
            settings.approved_research_hosts,
        )
    except ValidationError as exc:
        return _validation_error(exc)
    except ToolError as exc:
        return _tool_error(exc.code, exc.public_message)

    try:
        response = http_get(
            safe_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,text/plain;q=0.9",
            },
            timeout=(
                settings.connect_timeout_seconds,
                settings.read_timeout_seconds,
            ),
            allow_redirects=False,
            stream=True,
        )
        if 300 <= response.status_code < 400:
            return _tool_error(
                "unsafe_redirect",
                "Redirected webpages are not accepted.",
            )
        response.raise_for_status()
        content_type = (
            response.headers.get(
                "Content-Type",
                "",
            )
            .split(";", 1)[0]
            .lower()
        )
        if content_type not in {
            "text/html",
            "application/xhtml+xml",
            "text/plain",
        }:
            return _tool_error(
                "unsupported_content_type",
                "The webpage content type is not supported.",
            )

        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > settings.max_webpage_bytes:
            return _tool_error(
                "response_too_large",
                "The webpage is too large.",
            )

        body = bytearray()
        for chunk in response.iter_content(chunk_size=8_192):
            body.extend(chunk)
            if len(body) > settings.max_webpage_bytes:
                return _tool_error(
                    "response_too_large",
                    "The webpage is too large.",
                )
    except (requests.exceptions.RequestException, ValueError):
        return _tool_error(
            "webpage_unavailable",
            "The webpage could not be retrieved.",
        )

    soup = BeautifulSoup(bytes(body), "html.parser")
    for element in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        element.decompose()
    return soup.get_text("\n", strip=True)[: settings.max_tool_output_chars]


def add_research_note(
    job: ResearchJob,
    source: str,
    finding: str,
    evidence: str,
) -> dict[str, Any]:
    try:
        arguments = AddResearchNoteArguments(
            source=source,
            finding=finding,
            evidence=evidence,
        )
    except ValidationError as exc:
        return _validation_error(exc)

    note = job.add_note(
        source=arguments.source,
        finding=arguments.finding,
        evidence=arguments.evidence,
    )
    return {
        "status": "stored",
        "note_id": note.note_id,
        "note_count": len(job.notes()),
    }


def get_research_notes(job: ResearchJob) -> list[dict[str, str | None]]:
    return [note.as_dict() for note in job.notes()]


def record_evidence_assessment(
    job: ResearchJob,
    note_id: str,
    assessment_response: str | None,
) -> dict[str, Any]:
    """Record a Strands-produced assessment against its exact note ID.

    Invalid/missing model output is always recorded as UNKNOWN. The caller is
    responsible for using a per-request Strands Agent; this module performs no
    model invocation and has no provider-specific mutable state.
    """
    try:
        arguments = VerifyFindingArguments(note_id=note_id)
    except ValidationError as exc:
        return _validation_error(exc)

    note = job.get_note(str(arguments.note_id))
    if note is None:
        return _tool_error(
            "note_not_found",
            "The research note was not found.",
        )

    try:
        if not assessment_response:
            raise ValueError("Missing evidence assessment.")
        verdict = EvidenceVerdict.model_validate_json(assessment_response)
    except Exception:
        verdict = EvidenceVerdict(
            status=VerificationStatus.UNKNOWN,
            explanation="Evidence assessment was unavailable or invalid.",
        )

    updated = job.set_verification(
        note.note_id,
        status=verdict.status,
        explanation=verdict.explanation,
        method="llm_evidence_assessment",
    )
    assert updated is not None
    return {
        "note_id": updated.note_id,
        "status": updated.verification_status.value,
        "explanation": updated.verification_explanation,
        "method": updated.verification_method,
    }


def build_research_tools(
    job: ResearchJob,
    *,
    settings: Settings = SETTINGS,
) -> dict[str, Callable[..., Any]]:
    """Bind a fresh job to provider-neutral, validated tool functions."""

    def add_note(source: str, finding: str, evidence: str) -> dict[str, Any]:
        return add_research_note(job, source, finding, evidence)

    def get_notes() -> list[dict[str, str | None]]:
        return get_research_notes(job)

    def search(
        query: str,
        max_results: int = 5,
    ) -> list[dict[str, str]] | dict[str, Any]:
        return search_web(query, max_results, settings=settings)

    def read(url: str) -> str | dict[str, Any]:
        return read_webpage(url, settings=settings)

    add_note.__name__ = "add_research_note"
    get_notes.__name__ = "get_research_notes"
    search.__name__ = "search_web"
    read.__name__ = "read_webpage"

    return {
        "search_web": search,
        "read_webpage": read,
        "add_research_note": add_note,
        "get_research_notes": get_notes,
    }
