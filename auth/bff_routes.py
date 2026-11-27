"""Optional FastAPI routes for the injected browser BFF authentication service."""

from __future__ import annotations

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response

from auth.bff import (
    BffAuthenticationError,
    BffAuthenticationService,
    BffAuthenticationUnavailableError,
)
from auth.session import AUTH_RESPONSE_HEADERS


def create_bff_auth_router(service: BffAuthenticationService) -> APIRouter:
    """Create routes only when a reviewed composition explicitly supplies ``service``."""

    router = APIRouter(prefix="/auth", tags=["authentication"])

    @router.get("/login")
    def login() -> Response:
        try:
            start = service.start_login()
            session_cookie = _session_cookie(start.pre_auth_session_id, service)
        except BffAuthenticationUnavailableError:
            return _failure_response(503, "authentication_unavailable")
        except BffAuthenticationError:
            return _failure_response(401, "authentication_failed")
        response = RedirectResponse(start.authorization_url, status_code=status.HTTP_303_SEE_OTHER)
        _no_store(response)
        response.headers.append("Set-Cookie", session_cookie)
        return response

    @router.get("/callback")
    def callback(
        request: Request,
        state: str = "",
        code: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
        error_uri: str | None = None,
    ) -> Response:
        pre_auth_session_id = request.cookies.get(service.cookie_name, "")
        try:
            authenticated = service.complete_login(
                pre_auth_session_id=pre_auth_session_id,
                state=state,
                code=code,
                error=error,
                error_description=error_description,
                error_uri=error_uri,
            )
        except BffAuthenticationUnavailableError:
            return _failure_response(503, "authentication_unavailable")
        except BffAuthenticationError:
            return _failure_response(401, "authentication_failed")
        response = RedirectResponse(service.post_login_path, status_code=status.HTTP_303_SEE_OTHER)
        _no_store(response)
        response.headers.append("Set-Cookie", authenticated.session_cookie)
        return response

    @router.get("/session-status")
    def session_status(request: Request) -> Response:
        session_id = request.cookies.get(service.cookie_name, "")
        if not session_id:
            return _status_response(authenticated=False)
        try:
            authenticated = service.session_status(session_id)
        except BffAuthenticationUnavailableError:
            return _failure_response(503, "authentication_unavailable")
        except BffAuthenticationError:
            return _status_response(authenticated=False)
        role = next(iter(authenticated.user.identity.roles)).value
        response = _status_response(
            authenticated=True,
            role=role,
            csrf_token=authenticated.csrf_token,
        )
        response.headers.append("Set-Cookie", authenticated.session_cookie)
        return response

    @router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(request: Request) -> Response:
        session_id = request.cookies.get(service.cookie_name, "")
        origin = request.headers.get("Origin", "")
        csrf_token = request.headers.get("X-CSRF-Token", "")
        try:
            service.logout(
                session_id=session_id,
                origin=origin,
                csrf_token=csrf_token,
            )
        except BffAuthenticationUnavailableError:
            return _failure_response(503, "authentication_unavailable")
        except BffAuthenticationError:
            return _failure_response(403, "authentication_failed")
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        _no_store(response)
        response.headers.append("Set-Cookie", service.deletion_cookie())
        return response

    return router


def _session_cookie(session_id: str, service: BffAuthenticationService) -> str:
    """Use the service's reviewed policy without exposing its configuration."""

    return service.session_cookie(session_id)


def _status_response(
    *,
    authenticated: bool,
    role: str | None = None,
    csrf_token: str | None = None,
) -> JSONResponse:
    content: dict[str, object] = {"authenticated": authenticated}
    if authenticated:
        content["role"] = role
        content["csrf_token"] = csrf_token
    response = JSONResponse(content=content)
    _no_store(response)
    return response


def _failure_response(status_code: int, code: str) -> JSONResponse:
    response = JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": "Authentication is unavailable."}},
    )
    _no_store(response)
    return response


def _no_store(response: Response) -> None:
    response.headers.update(AUTH_RESPONSE_HEADERS)
