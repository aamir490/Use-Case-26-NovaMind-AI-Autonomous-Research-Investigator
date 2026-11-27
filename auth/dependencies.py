"""Opt-in FastAPI dependencies for future authenticated private routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from auth.models import AuthenticatedUser, Permission
from auth.service import AuthenticationError, AuthenticationService, AuthorizationError
from config import Settings
from rag.agentic import VerifiedPrincipal


def get_authentication_service(request: Request) -> AuthenticationService:
    """Read an explicitly installed service; no startup client or JWKS download."""
    service = getattr(request.app.state, "authentication_service", None)
    if not isinstance(service, AuthenticationService):
        raise HTTPException(status_code=503, detail="Authentication is unavailable.")
    return service


def require_authenticated(
    request: Request,
    service: Annotated[AuthenticationService, Depends(get_authentication_service)],
) -> AuthenticatedUser:
    authorization = request.headers.get("Authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token or " " in token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        return service.authenticate(token)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid access token.") from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Permission denied.") from exc


def require_legacy_sensitive_access(request: Request, settings: Settings) -> AuthenticatedUser | None:
    """Central policy: legacy model and research routes lock when auth is enabled."""
    if not settings.auth_enabled:
        return None
    service = get_authentication_service(request)
    return require_authenticated(request, service)


def require_user_or_admin(
    user: Annotated[AuthenticatedUser, Depends(require_authenticated)],
) -> AuthenticatedUser:
    if not user.identity.roles:
        raise HTTPException(status_code=403, detail="Permission denied.")
    return user


def require_admin(
    user: Annotated[AuthenticatedUser, Depends(require_authenticated)],
) -> AuthenticatedUser:
    if not user.permits(Permission.INGESTION_CONTROL):
        raise HTTPException(status_code=403, detail="Permission denied.")
    return user


def require_document_upload(
    user: Annotated[AuthenticatedUser, Depends(require_authenticated)],
) -> AuthenticatedUser:
    if not user.permits(Permission.DOCUMENT_UPLOAD):
        raise HTTPException(status_code=403, detail="Permission denied.")
    return user


def require_private_rag(
    user: Annotated[AuthenticatedUser, Depends(require_authenticated)],
) -> AuthenticatedUser:
    if not user.permits(Permission.PRIVATE_RAG):
        raise HTTPException(status_code=403, detail="Permission denied.")
    return user


def require_monitoring(
    user: Annotated[AuthenticatedUser, Depends(require_authenticated)],
) -> AuthenticatedUser:
    if not user.permits(Permission.MONITORING):
        raise HTTPException(status_code=403, detail="Permission denied.")
    return user


def resolve_trusted_principal(
    user: Annotated[AuthenticatedUser, Depends(require_user_or_admin)],
) -> VerifiedPrincipal:
    return user.principal
