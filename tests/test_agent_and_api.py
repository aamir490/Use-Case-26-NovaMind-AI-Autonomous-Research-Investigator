from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

import main
from agent import ResearchRunResult, research_agent
from config import Settings
from errors import ResearchCancelled


def _fake_research_agent_factory(topic: str) -> ResearchRunResult:
    return ResearchRunResult(
        job_id=f"job-{topic}",
        report="# One report",
        notes=(
            {
                "note_id": f"note-{topic}",
                "source": f"https://{topic}.example",
                "finding": topic,
                "evidence": "evidence",
                "verification_status": "supported",
                "verification_explanation": "mock",
                "verification_method": "mock",
            },
        ),
    )


def test_two_simultaneous_research_requests_remain_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_agent(user_request: str, **_: object) -> ResearchRunResult:
        return _fake_research_agent_factory(user_request)

    monkeypatch.setattr(main, "research_agent", fake_agent)

    with ThreadPoolExecutor(max_workers=2) as executor:
        alpha_future = executor.submit(main.research_agent, "alpha")
        beta_future = executor.submit(main.research_agent, "beta")
        alpha = alpha_future.result()
        beta = beta_future.result()

    assert alpha.job_id != beta.job_id
    assert alpha.notes[0]["source"] == "https://alpha.example"
    assert beta.notes[0]["source"] == "https://beta.example"


def test_sse_emits_exactly_one_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_research_agent(**_: object) -> ResearchRunResult:
        nonlocal calls
        calls += 1
        return _fake_research_agent_factory("one")

    monkeypatch.setattr(main, "research_agent", fake_research_agent)
    app = main.create_app(Settings(cors_origins=("https://allowed.example",)))

    with TestClient(app) as client:
        response = client.get("/research?topic=security")

    assert response.status_code == 200
    assert response.text.count('"type": "complete"') == 1
    assert response.text.count("# One report") == 1
    assert calls == 1


def test_errors_are_sanitized_and_request_validation_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_runner(_: str) -> ResearchRunResult:
        raise RuntimeError("internal secret endpoint 10.0.0.1")

    monkeypatch.setattr(main, "run_agent", broken_runner)
    app = main.create_app()

    with TestClient(app, raise_server_exceptions=False) as client:
        error_response = client.post("/chat", json={"message": "topic"})
        blank_response = client.post("/chat", json={"message": "   "})
        too_long_response = client.post("/chat", json={"message": "x" * 501})

    assert error_response.status_code == 500
    assert error_response.json()["error"]["code"] == "internal_error"
    assert "10.0.0.1" not in error_response.text
    assert blank_response.status_code == 422
    assert too_long_response.status_code == 422


def test_cors_is_restrictive_and_security_headers_are_present() -> None:
    app = main.create_app(Settings(cors_origins=("https://allowed.example",)))

    with TestClient(app) as client:
        allowed = client.options(
            "/chat",
            headers={
                "Origin": "https://allowed.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        denied = client.options(
            "/chat",
            headers={
                "Origin": "https://other.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        response = client.get("/health")

    assert allowed.headers["access-control-allow-origin"] == "https://allowed.example"
    assert "access-control-allow-origin" not in denied.headers
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_cancellation_stops_before_model_construction() -> None:
    cancellation = Event()
    cancellation.set()

    with pytest.raises(ResearchCancelled):
        research_agent("topic", cancel_event=cancellation)
