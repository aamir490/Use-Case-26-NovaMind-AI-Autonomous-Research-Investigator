"""Offline frontend contracts for the F2.3/F2.4 dashboard foundations."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from config import Settings
from main import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_ROOT = PROJECT_ROOT / "frontend"


def _frontend_file(name: str) -> str:
    return (FRONTEND_ROOT / name).read_text(encoding="utf-8")


def test_dashboard_contains_user_workspace_states_without_fake_data() -> None:
    document = _frontend_file("index.html")

    for required in (
        'id="overviewView"',
        'id="researchView"',
        'id="accountCard"',
        'id="accountStatus"',
        'id="signOutButton"',
        "Document Library",
        "Research History",
        'src="assets/novamind-logo.png"',
    ):
        assert required in document

    for forbidden in ("member-001", "job-001", "42%", "98.7%", "tenant-a"):
        assert forbidden not in document


def test_frontend_uses_cognito_pkce_and_memory_only_access_tokens() -> None:
    script = _frontend_file("auth.js")
    dashboard_script = _frontend_file("app.js")

    for required in (
        'cognitoBase: "https://ai-agent-novamind-dev.auth.us-east-1.amazoncognito.com",',
        'clientId: "1bgcr0ac91gumgpngtprhuk1em",',
        'scopes: "openid profile",',
        "global.crypto.getRandomValues",
        'code_challenge_method: "S256"',
        "global.sessionStorage.setItem",
        "transaction.state !== receivedState",
        "cleanCallbackUrl();",
        "accessToken: payload.access_token",
        "expiresAt: expiresAt",
    ):
        assert required in script

    session_block = script.split("function createClient", 1)[1].split("function redirectUri", 1)[0]
    assert "localStorage" not in session_block
    assert "window.localStorage.setItem(THEME_STORAGE_KEY, nextTheme);" in dashboard_script
    assert "/private/admin/status" not in dashboard_script
    assert "/auth/session-status" not in dashboard_script
    assert "/auth/logout" not in dashboard_script
    assert 'localStorage.setItem("role"' not in script
    assert 'localStorage.setItem("tenant_id"' not in script


def test_frontend_uses_authenticated_json_research_and_safe_rendering() -> None:
    document = _frontend_file("index.html")
    script = _frontend_file("app.js")

    for required in (
        'fetch(API_BASE + "/private/research", {',
        'method: "POST"',
        'Authorization: "Bearer " + state.session.accessToken',
        'Content-Type": "application/json"',
        "body: JSON.stringify({ question: topic })",
        "response.json()",
        "MAX_TOPIC_LENGTH = 4000",
        "REQUEST_TIMEOUT_MS = 25000",
        "new AbortController()",
        "state.activeController.abort()",
        "renderEvidenceAndCitations",
        'claims["cognito:groups"]',
        'elements.adminNavItem.hidden = role !== "Admin";',
    ):
        assert required in script

    for forbidden in ("text/event-stream", "EventSource", "/research?topic=", "readResearchStream"):
        assert forbidden not in script

    assert "textContent = message" in script
    assert "escapeHtml" in script
    assert 'aria-live="polite"' in document
    assert 'aria-label="Primary navigation"' in document
    assert 'class="skip-link"' in document
    assert 'maxlength="4000"' in document
    assert "prefers-reduced-motion" in _frontend_file("style.css")


def test_admin_dashboard_uses_protected_monitoring_without_fabricated_values() -> None:
    document = _frontend_file("admin.html")
    script = _frontend_file("admin.js")

    for required in (
        'src="auth.js"',
        'src="admin.js"',
        'id="adminSignIn"',
        'id="adminDashboard"',
        'id="refreshMonitoring"',
        "MONITORING",
        "Ingestion unavailable",
        "Tenant-safe ingestion administration is not enabled",
    ):
        assert required in document

    for required in (
        'authClient.startSignIn("Admin")',
        'authenticatedGet("/private/admin/status")',
        'authenticatedGet("/private/admin/research-metrics")',
        'method: "GET"',
        'Authorization: "Bearer " + session.accessToken',
        "payload.available !== true",
        "textContent",
        "REQUEST_TIMEOUT_MS = 8000",
    ):
        assert required in script

    for forbidden in (
        "/private/admin/ingestion",
        "method: \"POST\"",
        "localStorage.setItem(\"access_token\"",
        "localStorage.setItem(\"role\"",
        "fetch(API_BASE + \"/private/research\"",
    ):
        assert forbidden not in script


def test_admin_bff_routes_are_not_silently_enabled_by_default() -> None:
    response = TestClient(create_app(Settings()), raise_server_exceptions=False).get("/auth/session-status")

    assert response.status_code == 404
