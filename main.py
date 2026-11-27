"""FastAPI application for the Phase 0 local research prototype."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from agent import ResearchRunResult, research_agent, run_agent
from auth.bff import BffAuthenticationService
from auth.bff_routes import create_bff_auth_router
from auth.dependencies import require_legacy_sensitive_access
from auth.service import AuthenticationService
from config import SETTINGS, Settings
from errors import AppError, ResearchCancelled
from ingestion.document_access import DocumentAccessService
from ingestion.document_repository import DocumentRepository
from logging_config import logger
from private_api import (
    PrivateDocumentService,
    PrivateMonitoringService,
    PrivateResearchService,
    create_private_router,
)
from schemas import ChatRequest, ChatResponse, ResearchQuery

PROJECT_ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logger.info("application_started", extra={"event": "application_started"})
    yield
    logger.info("application_stopped", extra={"event": "application_stopped"})


def _error_response(
    code: str,
    message: str,
    status_code: int,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _consume_task_exception(task: asyncio.Task[ResearchRunResult]) -> None:
    if not task.cancelled():
        try:
            task.exception()
        except Exception:
            pass


def create_app(
    settings: Settings = SETTINGS,
    *,
    authentication_service: AuthenticationService | None = None,
    bff_authentication_service: BffAuthenticationService | None = None,
    enable_bff_auth_routes: bool = False,
    private_research_service: PrivateResearchService | None = None,
    private_document_service: PrivateDocumentService | None = None,
    private_document_repository: DocumentRepository | None = None,
    private_document_access_service: DocumentAccessService | None = None,
    private_monitoring_service: PrivateMonitoringService | None = None,
    serve_frontend: bool = True,
    enable_api_docs: bool = True,
) -> FastAPI:
    app = FastAPI(
        title="NovaMind AI",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if enable_api_docs else None,
        redoc_url="/redoc" if enable_api_docs else None,
        openapi_url="/openapi.json" if enable_api_docs else None,
    )
    if authentication_service is not None:
        app.state.authentication_service = authentication_service
    if enable_bff_auth_routes:
        if not settings.auth_enabled or not isinstance(bff_authentication_service, BffAuthenticationService):
            raise ValueError("BFF authentication routes require explicit reviewed composition.")
        app.state.bff_authentication_service = bff_authentication_service
        app.include_router(create_bff_auth_router(bff_authentication_service))
    elif bff_authentication_service is not None:
        raise ValueError("BFF authentication routes require explicit enablement.")
    if private_research_service is not None:
        app.state.private_research_service = private_research_service
    if private_document_service is not None:
        app.state.private_document_service = private_document_service
    if private_document_repository is not None:
        app.state.private_document_repository = private_document_repository
    if private_document_access_service is not None:
        app.state.private_document_access_service = private_document_access_service
    if private_monitoring_service is not None:
        app.state.private_monitoring_service = private_monitoring_service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(create_private_router(settings))

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/private/documents/") and (
            request.method == "DELETE" or request.url.path.endswith(("/preview", "/download"))
        ):
            response.headers["Cache-Control"] = "no-store, private"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'self'; "
            "frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        logger.warning(
            "application_error",
            extra={
                "event": "application_error",
                "code": exc.code,
            },
        )
        return _error_response(
            exc.code,
            exc.public_message,
            exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _: Request,
        __: RequestValidationError,
    ) -> JSONResponse:
        return _error_response(
            "invalid_request",
            "Request validation failed.",
            422,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_application_error",
            extra={
                "event": "unhandled_application_error",
                "code": type(exc).__name__,
            },
        )
        return _error_response(
            "internal_error",
            "An unexpected error occurred.",
            500,
        )

    if serve_frontend:
        app.mount(
            "/static",
            StaticFiles(directory=FRONTEND_DIR),
            name="static",
        )

        @app.get("/")
        async def home() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy"}

    @app.post("/chat", response_model=ChatResponse)
    async def chat(request: ChatRequest, http_request: Request) -> ChatResponse:
        require_legacy_sensitive_access(http_request, settings)
        result = await run_in_threadpool(run_agent, request.message)
        return ChatResponse(
            response=result.report,
            job_id=result.job_id,
        )

    @app.get("/research")
    async def research(
        request: Request,
        topic: str,
    ) -> StreamingResponse:
        require_legacy_sensitive_access(request, settings)
        try:
            validated_topic = ResearchQuery(topic=topic).topic
        except ValidationError as exc:
            raise AppError(
                "invalid_request",
                "Request validation failed.",
                422,
            ) from exc

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        cancellation = Event()

        def progress_callback(event: dict[str, object]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def run_pipeline() -> ResearchRunResult:
            return research_agent(
                user_request=validated_topic,
                max_steps=settings.max_research_steps,
                progress_callback=progress_callback,
                cancel_event=cancellation,
                settings=settings,
            )

        async def event_stream() -> AsyncIterator[str]:
            task: asyncio.Task[ResearchRunResult] = asyncio.create_task(asyncio.to_thread(run_pipeline))
            disconnected = False
            try:
                while not task.done() or not queue.empty():
                    if await request.is_disconnected():
                        disconnected = True
                        cancellation.set()
                        break
                    try:
                        event = await asyncio.wait_for(
                            queue.get(),
                            timeout=0.25,
                        )
                        yield f"data: {json.dumps(event)}\n\n"
                    except TimeoutError:
                        continue

                if disconnected:
                    return

                try:
                    result = await task
                except ResearchCancelled:
                    event = {
                        "type": "error",
                        "code": "research_cancelled",
                        "message": "Research was cancelled.",
                    }
                    yield f"data: {json.dumps(event)}\n\n"
                except AppError as exc:
                    event = {
                        "type": "error",
                        "code": exc.code,
                        "message": exc.public_message,
                    }
                    yield f"data: {json.dumps(event)}\n\n"
                except Exception:
                    logger.error(
                        "research_stream_failed",
                        extra={"event": "research_stream_failed"},
                    )
                    event = {
                        "type": "error",
                        "code": "research_failed",
                        "message": "Research could not be completed.",
                    }
                    yield f"data: {json.dumps(event)}\n\n"
                else:
                    event = {
                        "type": "complete",
                        "report": result.report,
                        "job_id": result.job_id,
                    }
                    yield f"data: {json.dumps(event)}\n\n"
            except asyncio.CancelledError:
                cancellation.set()
                raise
            finally:
                cancellation.set()
                if not task.done():
                    task.add_done_callback(_consume_task_exception)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            },
        )

    return app


_API_ONLY = os.getenv("NOVAMIND_RUNTIME_API_ONLY", "false").lower() == "true"
app = create_app(serve_frontend=not _API_ONLY, enable_api_docs=not _API_ONLY)
