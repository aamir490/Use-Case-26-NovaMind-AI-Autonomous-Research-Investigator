"""Protected Phase 3B API routes with server-derived identity boundaries."""

from __future__ import annotations

import base64
import binascii
from time import monotonic
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from auth.dependencies import require_document_upload, require_monitoring, require_private_rag
from auth.models import AuthenticatedUser, MembershipStatus, Permission
from config import Settings
from ingestion.deletion import DeleteConflict, DeleteNotFound, enabled as deletion_enabled
from ingestion.document_access import AccessNotFound, AccessUnavailable, PreviewUnsupported
from ingestion.models import IngestionResult, IngestionStatus
from ingestion.upload_identity import derive_document_id, validate_upload_request_id
from rag.agentic import AgenticRagResult, AgenticRagStatus
from rag.models import TrustedAccessContext


class PrivateResearchService(Protocol):
    def research(
        self,
        question: str,
        user: AuthenticatedUser | None,
        **kwargs: Any,
    ) -> AgenticRagResult: ...


class PrivateDocumentService(Protocol):
    def ingest(
        self,
        *,
        filename: str,
        content: bytes,
        access_context: TrustedAccessContext | None,
        declared_content_type: str | None = None,
        request_id: str | None = None,
    ) -> IngestionResult: ...


class PrivateMonitoringService(Protocol):
    def status(self) -> dict[str, Any]: ...

    def research_metrics(self, window: str = "1h") -> dict[str, Any]: ...

    def observability_metrics(self, window: str = "1h") -> dict[str, Any]: ...

    def record_research(self, *, successful: bool, latency_ms: int) -> None: ...


class PrivateResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(..., min_length=1, max_length=4_000)


class PrivateDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    filename: str = Field(..., min_length=1, max_length=255)
    content_base64: str = Field(..., min_length=1, max_length=4_194_304)
    content_type: str | None = Field(None, max_length=255)
    request_id: str = Field(..., min_length=36, max_length=36)


def _get_state_service(request: Request, name: str, method: str) -> Any:
    service = getattr(request.app.state, name, None)
    if service is None or not callable(getattr(service, method, None)):
        raise HTTPException(status_code=503, detail="Private service is unavailable.")
    return service


def get_private_research_service(request: Request) -> PrivateResearchService:
    return _get_state_service(request, "private_research_service", "research")


def get_private_document_service(request: Request) -> PrivateDocumentService:
    return _get_state_service(request, "private_document_service", "ingest")


def get_private_monitoring_service(request: Request) -> PrivateMonitoringService:
    service = _get_state_service(request, "private_monitoring_service", "status")
    if not callable(getattr(service, "research_metrics", None)):
        raise HTTPException(status_code=503, detail="Private service is unavailable.")
    return service


def _optional_monitoring_service(request: Request) -> PrivateMonitoringService | None:
    service = getattr(request.app.state, "private_monitoring_service", None)
    if callable(getattr(service, "record_research", None)):
        return service
    return None


def _rag_response(result: AgenticRagResult) -> dict[str, Any]:
    return {
        "status": result.status,
        "question": result.question,
        "answer": result.answer,
        "evidence": jsonable_encoder(result.evidence),
        "citations": jsonable_encoder(result.citations),
        "invalid_citation_markers": list(result.invalid_citation_markers),
        "unresolved_claims": list(result.unresolved_claims),
        "error_code": result.error_code,
    }


def _ingestion_response(result: IngestionResult) -> dict[str, Any]:
    return {
        "status": result.status,
        "document_id": result.document.document_id if result.document is not None else None,
        "error": (
            {"code": result.error.code, "message": result.error.message} if result.error is not None else None
        ),
    }


def create_private_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/private", tags=["private"])

    @router.post("/research")
    def private_research(
        payload: PrivateResearchRequest,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
        service: Annotated[PrivateResearchService, Depends(get_private_research_service)],
    ) -> dict[str, Any]:
        if not settings.rag_enabled or not settings.agentic_rag_enabled:
            raise HTTPException(status_code=503, detail="Private research is unavailable.")
        if len(payload.question) > settings.rag_max_query_chars:
            raise HTTPException(status_code=422, detail="Request validation failed.")
        monitoring = _optional_monitoring_service(request)
        started = monotonic()
        successful = False
        try:
            result = service.research(payload.question, user)
            if result.status is AgenticRagStatus.AUTHORIZATION_ERROR:
                raise HTTPException(status_code=403, detail="Permission denied.")
            if result.status in {
                AgenticRagStatus.DISABLED,
                AgenticRagStatus.RETRIEVAL_ERROR,
                AgenticRagStatus.AGENT_ERROR,
            }:
                raise HTTPException(status_code=503, detail="Private research is unavailable.")
            successful = True
            return _rag_response(result)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Private research is unavailable.") from exc
        finally:
            if monitoring is not None:
                try:
                    monitoring.record_research(
                        successful=successful,
                        latency_ms=max(0, round((monotonic() - started) * 1_000)),
                    )
                except Exception:
                    pass

    @router.get("/documents")
    def list_private_documents(
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        repository = _get_state_service(
            request, "private_document_repository", "list_documents"
        )
        try:
            return repository.list_documents(
                context=user.principal.access_context,
                limit=limit,
                cursor=cursor,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail="Invalid document listing parameters.",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Document listing is unavailable.",
            ) from exc

    @router.post("/documents", status_code=status.HTTP_201_CREATED)
    def upload_private_document(
        payload: PrivateDocumentRequest,
        user: Annotated[AuthenticatedUser, Depends(require_document_upload)],
        service: Annotated[PrivateDocumentService, Depends(get_private_document_service)],
    ) -> dict[str, Any]:
        if not settings.ingestion_enabled:
            raise HTTPException(status_code=503, detail="Document ingestion is unavailable.")
        try:
            validate_upload_request_id(payload.request_id)
            content = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Request validation failed.") from exc
        if not content or len(content) > min(settings.max_document_bytes, 3_145_728):
            raise HTTPException(status_code=422, detail="Request validation failed.")
        try:
            result = service.ingest(
                filename=payload.filename,
                content=content,
                access_context=user.principal.access_context,
                declared_content_type=payload.content_type,
                request_id=payload.request_id,
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Document ingestion is unavailable.") from exc
        if result.status is IngestionStatus.AUTHORIZATION_ERROR:
            raise HTTPException(status_code=403, detail="Permission denied.")
        if result.error is not None and result.error.code == "upload_conflict":
            raise HTTPException(
                status_code=409,
                detail="Upload request conflicts with an existing document.",
            )
        if result.error is not None and result.error.code == "upload_unconfirmed":
            raise HTTPException(
                status_code=409,
                detail="Upload confirmation is pending. Check document status.",
            )
        if result.status is IngestionStatus.VALIDATION_ERROR:
            raise HTTPException(status_code=422, detail="Request validation failed.")
        if result.status is not IngestionStatus.SUCCESS:
            raise HTTPException(status_code=503, detail="Document ingestion is unavailable.")
        return _ingestion_response(result)

    def _owned_document_status(
        request: Request,
        user: AuthenticatedUser,
        document_id: str,
    ) -> dict[str, Any]:
        repository = _get_state_service(
            request,
            "private_document_repository",
            "get_document_status",
        )

        try:
            result = repository.get_document_status(
                context=user.principal.access_context,
                document_id=document_id,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail="Invalid document identifier.",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Document status is unavailable.",
            ) from exc

        if result is None:
            raise HTTPException(
                status_code=404,
                detail="Document not found.",
            )

        return result

    @router.get("/documents/uploads/{request_id}")
    def private_upload_status(
        request_id: str,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_document_upload)],
    ) -> dict[str, Any]:
        try:
            document_id = derive_document_id(
                context=user.principal.access_context,
                request_id=request_id,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail="Invalid upload request identifier.",
            ) from exc

        return _owned_document_status(request, user, document_id)

    @router.get("/documents/{document_id}")
    def private_document_status(
        document_id: str,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
    ) -> dict[str, Any]:
        return _owned_document_status(request, user, document_id)

    def _document_content(
        document_id: str, request: Request, user: AuthenticatedUser, *, preview: bool,
    ) -> Response:
        service = _get_state_service(request, "private_document_access_service", "read")
        try:
            result = service.read(user=user, document_id=document_id, preview=preview)
        except AccessNotFound as exc:
            raise HTTPException(status_code=404, detail="Document not found.") from exc
        except PreviewUnsupported as exc:
            raise HTTPException(status_code=415, detail="Preview is unavailable.") from exc
        except AccessUnavailable as exc:
            raise HTTPException(status_code=409, detail="Verified document source is unavailable.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid document identifier.") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Document access is unavailable.") from exc
        return Response(
            content=result.content,
            media_type="application/octet-stream",
            headers={
                "Cache-Control": "no-store, private",
                "Content-Disposition": result.disposition,
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/documents/{document_id}/preview", response_class=Response)
    def private_document_preview(
        document_id: str,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
    ) -> Response:
        return _document_content(document_id, request, user, preview=True)

    @router.get("/documents/{document_id}/download", response_class=Response)
    def private_document_download(
        document_id: str,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
    ) -> Response:
        return _document_content(document_id, request, user, preview=False)

    @router.delete("/documents/{document_id}", status_code=status.HTTP_202_ACCEPTED)
    def private_document_delete(
        document_id: str,
        request: Request,
        user: Annotated[AuthenticatedUser, Depends(require_private_rag)],
    ) -> dict[str, Any]:
        if user.membership.status is not MembershipStatus.ACTIVE or not user.permits(Permission.DOCUMENT_UPLOAD):
            raise HTTPException(status_code=403, detail="Permission denied.")
        if not deletion_enabled():
            raise HTTPException(status_code=503, detail="Document deletion is unavailable.")
        repository = _get_state_service(request, "private_document_repository", "request_deletion")
        try:
            return repository.request_deletion(context=user.principal.access_context, document_id=document_id)
        except DeleteNotFound as exc:
            raise HTTPException(status_code=404, detail="Document not found.") from exc
        except DeleteConflict as exc:
            raise HTTPException(status_code=409, detail="Document is not eligible for deletion.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid document identifier.") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Document deletion could not be confirmed.") from exc

    @router.get("/admin/status")
    def private_admin_status(
        user: Annotated[AuthenticatedUser, Depends(require_monitoring)],
        service: Annotated[PrivateMonitoringService, Depends(get_private_monitoring_service)],
    ) -> dict[str, Any]:
        del user
        try:
            return service.status()
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Monitoring is unavailable.") from exc

    @router.get("/admin/research-metrics")
    def private_admin_research_metrics(
        user: Annotated[AuthenticatedUser, Depends(require_monitoring)],
        service: Annotated[PrivateMonitoringService, Depends(get_private_monitoring_service)],
        window: str = "1h",
        detail: str = "summary",
    ) -> dict[str, Any]:
        del user
        if window not in {"1h", "6h", "24h"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Unsupported monitoring window.",
            )
        try:
            if detail == "summary":
                return service.research_metrics(window)
            if detail == "observability":
                observability = getattr(service, "observability_metrics", None)
                if not callable(observability):
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Monitoring is unavailable.",
                    )
                return observability(window)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Unsupported monitoring detail.",
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Monitoring is unavailable.") from exc

    return router
