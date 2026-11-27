"""Offline contracts for the Phase D1 minimal AWS smoke foundation."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from lambda_health_handler import handler
from scripts.build_phase_d1_smoke_lambda import build_archive

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SMOKE_FRONTEND = PROJECT_ROOT / "frontend" / "smoke"


def _event(*, method: str = "GET", path: str = "/health") -> dict[str, object]:
    return {
        "version": "2.0",
        "rawPath": path,
        "requestContext": {"http": {"method": method, "path": path}},
    }


def test_health_handler_accepts_api_gateway_v2_get() -> None:
    response = handler(_event(), None)

    assert response["statusCode"] == 200
    assert response["isBase64Encoded"] is False
    assert json.loads(response["body"]) == {"status": "ok"}
    assert response["headers"]["Cache-Control"].startswith("no-store")
    assert response["headers"]["X-Content-Type-Options"] == "nosniff"


def test_health_handler_rejects_unsupported_methods_and_paths() -> None:
    method_response = handler(_event(method="POST"), None)
    path_response = handler(_event(path="/private/admin/status"), None)
    malformed_response = handler({"version": "2.0"}, None)

    assert method_response["statusCode"] == 405
    assert method_response["headers"]["Allow"] == "GET"
    assert path_response["statusCode"] == 404
    assert malformed_response["statusCode"] == 400


def test_health_handler_has_no_full_application_or_aws_runtime_dependency() -> None:
    source = (PROJECT_ROOT / "lambda_health_handler.py").read_text(encoding="utf-8").lower()

    for forbidden in ("fastapi", "boto3", "bedrock", "cognito", "dynamodb", "strands", "requests"):
        assert forbidden not in source


def test_smoke_frontend_is_isolated_and_has_no_protected_api_calls() -> None:
    document = (SMOKE_FRONTEND / "index.html").read_text(encoding="utf-8")
    stylesheet = (SMOKE_FRONTEND / "style.css").read_text(encoding="utf-8")

    assert "NovaMind AI" in document
    assert "Limited deployment preview" in document
    assert "../assets/novamind-logo.png" in document
    assert (PROJECT_ROOT / "frontend" / "assets" / "novamind-logo.png").is_file()
    assert "fetch(" not in document
    assert "<script" not in document.lower()
    for forbidden in ("/private/", "/auth/", "/research", "bedrock", "cognito"):
        assert forbidden not in document.lower()
    assert "prefers-reduced-motion" in stylesheet


def test_smoke_archive_contains_only_the_dedicated_handler(tmp_path: Path) -> None:
    archive_path, checksum_path = build_archive(tmp_path)

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()

    assert names == ["lambda_health_handler.py"]
    assert ".env" not in names
    assert ".git" not in names
    assert not any(name.startswith("tests/") for name in names)
    assert not any(name.startswith("frontend/") for name in names)
    expected_digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    assert checksum_path.read_text(encoding="utf-8") == (f"{expected_digest}  {archive_path.name}\n")


def test_d1_artifact_uses_new_naming_and_checksum_manifest():
    builder = (PROJECT_ROOT / "scripts" / "build_phase_d1_smoke_lambda.py").read_text(encoding="utf-8")

    assert 'ARCHIVE_NAME = "ai-agent-novamind-health-dev.zip"' in builder
    assert "novamind-aiagent" not in builder
    assert ".sha256" in builder
