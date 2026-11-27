"""Offline route-policy manifest for a future API Gateway/Lambda integration."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from fastapi import FastAPI


class RouteAccess(StrEnum):
    """Future gateway authorization classification; not a runtime bypass control."""

    PUBLIC_HEALTH = "public_health"
    PROTECTED_USER = "protected_user"
    PROTECTED_ADMIN = "protected_admin"
    DENIED = "denied"


class RoutePolicyError(ValueError):
    """Raised when a proposed deployment route policy is unsafe."""


@dataclass(frozen=True)
class RouteManifestEntry:
    path: str
    method: str
    access: RouteAccess

    @property
    def is_sensitive(self) -> bool:
        return self.access in {RouteAccess.PROTECTED_USER, RouteAccess.PROTECTED_ADMIN}


def build_route_manifest(app: FastAPI) -> tuple[RouteManifestEntry, ...]:
    """Classify every actual FastAPI method route for future perimeter review.

    Unknown and catch-all routes are denied. This manifest does not replace the
    existing FastAPI JWT, trusted-membership, tenant, owner, or role dependencies.
    """

    entries: dict[tuple[str, str], RouteManifestEntry] = {}
    for route, path in _iter_registered_routes(app.routes):
        methods = getattr(route, "methods", None)
        if not isinstance(methods, (set, frozenset)) or not methods:
            method = "MOUNT" if type(route).__name__ == "Mount" else "UNSUPPORTED"
            entries[(path, method)] = RouteManifestEntry(
                path=path,
                method=method,
                access=RouteAccess.DENIED,
            )
            continue
        for method in sorted(methods):
            if method in {"HEAD", "OPTIONS"}:
                continue
            entry = RouteManifestEntry(
                path=path,
                method=method,
                access=_classify_route(route=route, path=path, method=method),
            )
            key = (path, method)
            existing = entries.get(key)
            if existing is not None and existing.access is not entry.access:
                raise RoutePolicyError("Conflicting route authorization classifications.")
            entries[key] = entry
    return tuple(entries.values())


def _iter_registered_routes(
    routes: Sequence[Any],
    *,
    prefix: str = "",
    ancestors: frozenset[int] = frozenset(),
) -> Iterable[tuple[object, str]]:
    for route in routes:
        route_identity = id(route)
        if route_identity in ancestors:
            raise RoutePolicyError("Recursive route registration cannot be manifested.")
        route_ancestors = ancestors | {route_identity}
        nested_router = getattr(route, "router", None)
        if nested_router is None:
            nested_router = getattr(route, "original_router", None)
        nested_routes = getattr(nested_router, "routes", None)
        nested_prefix = getattr(route, "prefix", "")
        if isinstance(nested_routes, Sequence) and not isinstance(nested_routes, (str, bytes)):
            yield from _iter_registered_routes(
                nested_routes,
                prefix=_join_route_path(prefix, nested_prefix),
                ancestors=route_ancestors,
            )
            continue

        path = getattr(route, "path", None)
        if isinstance(path, str):
            yield route, _join_route_path(prefix, path)


def _join_route_path(prefix: str, path: str) -> str:
    if not prefix:
        return path
    if not path:
        return prefix
    if path == prefix or path.startswith(f"{prefix}/"):
        return path
    return f"{prefix.rstrip('/')}/{path.lstrip('/')}"


def validate_deployment_route_policy(
    entries: tuple[RouteManifestEntry, ...], *, authentication_enabled: bool
) -> None:
    """Reject deployment policies that expose sensitive or unreviewed routes."""

    if any(entry.is_sensitive for entry in entries) and not authentication_enabled:
        raise RoutePolicyError("Authentication must be enabled for sensitive routes.")
    if any(entry.access is RouteAccess.DENIED for entry in entries):
        raise RoutePolicyError("Undecided or catch-all routes must not be deployed.")


def _classify_route(*, route: object, path: str, method: str) -> RouteAccess:
    if path == "/health" and method == "GET":
        return RouteAccess.PUBLIC_HEALTH
    if path.startswith("/private/admin") or _requires_admin(route):
        return RouteAccess.PROTECTED_ADMIN
    if path.startswith("/private/"):
        return RouteAccess.PROTECTED_USER
    if (path, method) in {("/chat", "POST"), ("/research", "GET")}:
        return RouteAccess.PROTECTED_USER
    return RouteAccess.DENIED


def _requires_admin(route: object) -> bool:
    dependant = getattr(route, "dependant", None)
    dependencies = getattr(dependant, "dependencies", ())
    return any(
        getattr(getattr(dependency, "call", None), "__name__", None) == "require_admin"
        for dependency in dependencies
    )
