"""Offline checks for future Lambda/API route authorization planning."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from auth.route_manifest import (
    RouteAccess,
    RouteManifestEntry,
    RoutePolicyError,
    build_route_manifest,
    validate_deployment_route_policy,
)
from config import Settings
from main import app, create_app
from private_api import create_private_router

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _access_by_route() -> dict[tuple[str, str], RouteAccess]:
    return {(entry.path, entry.method): entry.access for entry in build_route_manifest(app)}


def _dependency_names(application: FastAPI | APIRouter, path: str, method: str) -> set[str]:
    route = next(
        route
        for route in application.routes
        if isinstance(route, APIRoute) and route.path == path and method in route.methods
    )
    names: set[str] = set()

    def visit(dependencies: list[object]) -> None:
        for dependency in dependencies:
            call = getattr(dependency, "call", None)
            name = getattr(call, "__name__", None)
            if isinstance(name, str):
                names.add(name)
            visit(getattr(dependency, "dependencies", []))

    visit(route.dependant.dependencies)
    return names


def test_manifest_is_built_from_actual_application_routes() -> None:
    access_by_route = _access_by_route()

    assert access_by_route[("/health", "GET")] is RouteAccess.PUBLIC_HEALTH
    assert access_by_route[("/chat", "POST")] is RouteAccess.PROTECTED_USER
    assert access_by_route[("/research", "GET")] is RouteAccess.PROTECTED_USER


def test_private_routes_are_protected_and_admin_routes_are_distinguished() -> None:
    protected_app = create_app(Settings(auth_enabled=True))
    entries = build_route_manifest(protected_app)
    private_entries = [entry for entry in entries if entry.path.startswith("/private/")]

    assert private_entries
    assert all(entry.access is not RouteAccess.DENIED for entry in private_entries)
    assert next(entry for entry in private_entries if entry.path == "/private/admin/status").access is (
        RouteAccess.PROTECTED_ADMIN
    )
    assert (
        next(entry for entry in private_entries if entry.path == "/private/admin/research-metrics").access
        is RouteAccess.PROTECTED_ADMIN
    )


def test_undecided_and_catch_all_routes_fail_closed() -> None:
    entries = (
        RouteManifestEntry("/health", "GET", RouteAccess.PUBLIC_HEALTH),
        RouteManifestEntry("/{path:path}", "GET", RouteAccess.DENIED),
    )

    with pytest.raises(RoutePolicyError, match="Undecided or catch-all routes"):
        validate_deployment_route_policy(entries, authentication_enabled=True)


def test_sensitive_routes_cannot_be_deployed_with_authentication_disabled() -> None:
    entries = (RouteManifestEntry("/chat", "POST", RouteAccess.PROTECTED_USER),)

    with pytest.raises(RoutePolicyError, match="Authentication must be enabled"):
        validate_deployment_route_policy(entries, authentication_enabled=False)


def test_only_health_is_explicitly_public() -> None:
    entries = build_route_manifest(app)

    assert [entry for entry in entries if entry.access is RouteAccess.PUBLIC_HEALTH] == [
        RouteManifestEntry("/health", "GET", RouteAccess.PUBLIC_HEALTH)
    ]


def test_mounted_static_and_builtin_documentation_routes_are_explicitly_denied() -> None:
    access_by_route = _access_by_route()

    assert access_by_route[("/static", "MOUNT")] is RouteAccess.DENIED
    assert access_by_route[("/docs", "GET")] is RouteAccess.DENIED
    assert access_by_route[("/redoc", "GET")] is RouteAccess.DENIED
    assert access_by_route[("/openapi.json", "GET")] is RouteAccess.DENIED


def test_actual_manifest_cannot_be_approved_while_denied_routes_remain() -> None:
    with pytest.raises(RoutePolicyError, match="Undecided or catch-all routes"):
        validate_deployment_route_policy(build_route_manifest(app), authentication_enabled=True)


def test_lambda_adapter_is_an_explicit_missing_dependency_blocker() -> None:
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()

    assert "mangum" not in pyproject
    assert not (PROJECT_ROOT / "lambda_handler.py").exists()


def test_existing_private_authentication_dependencies_remain_the_integration_boundary() -> None:
    default_app = create_app(Settings())
    private_router = create_private_router(Settings())

    assert Settings().auth_enabled is False
    assert {
        "get_authentication_service",
        "require_authenticated",
        "require_private_rag",
    } <= _dependency_names(private_router, "/private/research", "POST")
    assert {
        "get_authentication_service",
        "require_authenticated",
        "require_document_upload",
    } <= _dependency_names(private_router, "/private/documents", "POST")
    assert {
        "get_authentication_service",
        "require_authenticated",
        "require_monitoring",
        "get_private_monitoring_service",
    } <= _dependency_names(private_router, "/private/admin/status", "GET")
    assert {
        "get_authentication_service",
        "require_authenticated",
        "require_monitoring",
        "get_private_monitoring_service",
    } <= _dependency_names(private_router, "/private/admin/research-metrics", "GET")

    response = TestClient(default_app, raise_server_exceptions=False).post(
        "/private/research",
        json={"question": "must remain protected"},
    )
    assert response.status_code == 503


def test_route_manifest_has_no_aws_client_or_deployment_behavior() -> None:
    source = (PROJECT_ROOT / "auth" / "route_manifest.py").read_text(encoding="utf-8").lower()
    backend_template = (
        PROJECT_ROOT / "infra" / "cloudformation" / "templates" / "phase4b4-backend-nondeployable.yaml"
    ).read_text(encoding="utf-8")

    for forbidden in ("boto3", "bedrock", "cloudformation", "function url", "create_client"):
        assert forbidden not in source
    assert "AWS::Lambda::Url" not in backend_template
