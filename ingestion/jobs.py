"""Explicit Bedrock Knowledge Base ingestion-job control-plane adapter."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from config import SETTINGS, Settings
from ingestion.client import create_bedrock_agent_client
from ingestion.lifecycle import DocumentAuthorizationError, DocumentLifecycleRecord, require_indexing_eligible
from ingestion.models import (
    IngestionError,
    IngestionJob,
    IngestionResult,
    IngestionStatus,
)
from rag.models import TrustedAccessContext


class BedrockIngestionJobService:
    """Start or inspect jobs only when explicitly called by trusted backend code."""

    def __init__(
        self,
        *,
        settings: Settings = SETTINGS,
        client: Any | None = None,
        client_factory: Callable[[Settings], Any] | None = create_bedrock_agent_client,
    ) -> None:
        self._settings = settings
        self._client = client
        self._client_factory = client_factory

    def start(
        self,
        *,
        lifecycle_record: DocumentLifecycleRecord | None,
        access_context: TrustedAccessContext | None,
    ) -> IngestionResult:
        error = self._configuration_error()
        if error is not None:
            return error
        try:
            require_indexing_eligible(lifecycle_record, access_context)
        except DocumentAuthorizationError:
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "indexing_lifecycle_required",
                "Document ingestion requires authorized indexing state.",
            )
        if self._client is None and self._client_factory is None:
            return self._error(
                IngestionStatus.JOB_ERROR,
                "ingestion_client_unavailable",
                "Document ingestion is currently unavailable.",
            )

        try:
            client = self._client or self._client_factory(self._settings)
            response = client.start_ingestion_job(
                knowledgeBaseId=self._settings.knowledge_base_id,
                dataSourceId=self._settings.knowledge_base_data_source_id,
                clientToken=str(uuid4()),
            )
        except Exception:
            return self._error(
                IngestionStatus.JOB_ERROR,
                "ingestion_start_failed",
                "Document ingestion is currently unavailable.",
            )
        return self._job_result(response)

    def get_status(
        self,
        job_id: str,
        *,
        lifecycle_record: DocumentLifecycleRecord | None,
        access_context: TrustedAccessContext | None,
    ) -> IngestionResult:
        error = self._configuration_error()
        if error is not None:
            return error
        try:
            require_indexing_eligible(lifecycle_record, access_context)
        except DocumentAuthorizationError:
            return self._error(
                IngestionStatus.AUTHORIZATION_ERROR,
                "indexing_lifecycle_required",
                "Document ingestion requires authorized indexing state.",
            )
        if not isinstance(job_id, str) or not job_id.strip():
            return self._error(
                IngestionStatus.VALIDATION_ERROR,
                "ingestion_job_id_invalid",
                "Ingestion job status is invalid.",
            )
        if self._client is None and self._client_factory is None:
            return self._error(
                IngestionStatus.JOB_ERROR,
                "ingestion_client_unavailable",
                "Document ingestion is currently unavailable.",
            )

        try:
            client = self._client or self._client_factory(self._settings)
            response = client.get_ingestion_job(
                knowledgeBaseId=self._settings.knowledge_base_id,
                dataSourceId=self._settings.knowledge_base_data_source_id,
                ingestionJobId=job_id,
            )
        except Exception:
            return self._error(
                IngestionStatus.JOB_ERROR,
                "ingestion_status_failed",
                "Document ingestion is currently unavailable.",
            )
        return self._job_result(response)

    def _configuration_error(self) -> IngestionResult | None:
        if not self._settings.ingestion_enabled:
            return self._error(
                IngestionStatus.DISABLED,
                "ingestion_disabled",
                "Document ingestion is disabled.",
            )
        if not self._settings.knowledge_base_id:
            return self._error(
                IngestionStatus.CONFIGURATION_ERROR,
                "knowledge_base_not_configured",
                "Document ingestion is not configured.",
            )
        if not self._settings.knowledge_base_data_source_id:
            return self._error(
                IngestionStatus.CONFIGURATION_ERROR,
                "data_source_not_configured",
                "Document ingestion is not configured.",
            )
        return None

    def _job_result(self, response: Any) -> IngestionResult:
        if not isinstance(response, dict):
            return self._error(
                IngestionStatus.INVALID_RESPONSE,
                "invalid_ingestion_response",
                "Document ingestion returned an invalid response.",
            )
        job = response.get("ingestionJob")
        if not isinstance(job, dict):
            return self._error(
                IngestionStatus.INVALID_RESPONSE,
                "invalid_ingestion_response",
                "Document ingestion returned an invalid response.",
            )
        job_id = job.get("ingestionJobId")
        status = job.get("status")
        statistics = job.get("statistics", {})
        if (
            not isinstance(job_id, str)
            or not job_id
            or not isinstance(status, str)
            or not isinstance(statistics, dict)
        ):
            return self._error(
                IngestionStatus.INVALID_RESPONSE,
                "invalid_ingestion_response",
                "Document ingestion returned an invalid response.",
            )
        return IngestionResult(
            status=IngestionStatus.SUCCESS,
            job=IngestionJob(
                job_id=job_id,
                status=status,
                statistics=statistics,
            ),
        )

    @staticmethod
    def _error(
        status: IngestionStatus,
        code: str,
        message: str,
    ) -> IngestionResult:
        return IngestionResult(
            status=status,
            error=IngestionError(code=code, message=message),
        )
