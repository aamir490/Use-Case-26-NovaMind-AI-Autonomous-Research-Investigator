"""Disabled-by-default EventBridge-invoked handler for durable document indexing work."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from botocore.config import Config as BotocoreConfig

from config import SETTINGS, Settings
from ingestion.client import create_direct_bedrock_agent_client
from ingestion.deletion import DeletionWorker, enabled as deletion_enabled
from ingestion.direct_documents import DirectKnowledgeBaseDocumentService
from ingestion.immutable_source import ImmutableSourcePreparer
from ingestion.work_repository import IngestionWorkRepository
from ingestion.worker import DurableIngestionWorker, IngestionWorkerReport
from logging_config import logger

_worker: DurableIngestionWorker | None = None


def handler(event: Mapping[str, Any], context: object) -> dict[str, Any]:
    """Process a bounded due-work batch only when the D3 flag is explicitly enabled."""

    del event
    if not SETTINGS.durable_ingestion_worker_enabled:
        return asdict(IngestionWorkerReport(enabled=False))
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    if not callable(remaining):
        return asdict(IngestionWorkerReport(enabled=True, stopped_for_time=True))
    request_id = getattr(context, "aws_request_id", None)
    if not isinstance(request_id, str) or not request_id:
        return asdict(IngestionWorkerReport(enabled=True, stopped_for_time=True))

    global _worker
    try:
        if _worker is None:
            _worker = _create_worker(SETTINGS)
        report = asdict(
            _worker.process_due_work(
                worker_id=f"d3-index-worker-{request_id}",
                remaining_millis=remaining,
            )
        )
        if deletion_enabled() and remaining() >= 85_000:
            try:
                report["deletion"] = _create_deletion_worker(SETTINGS).process_one(
                    worker_id=f"d5-delete-worker-{request_id}", remaining=remaining,
                )
            except Exception as exc:
                logger.error("durable_deletion_worker_unavailable", extra={
                    "event": "durable_deletion_worker_unavailable", "code": type(exc).__name__,
                })
                report["deletion"] = "unavailable"
        return report
    except Exception as exc:
        logger.error(
            "durable_ingestion_worker_unavailable",
            extra={"event": "durable_ingestion_worker_unavailable", "code": type(exc).__name__},
        )
        return {"enabled": True, "unavailable": True}


def _create_worker(settings: Settings) -> DurableIngestionWorker:
    """Compose only worker-scoped clients after its explicit feature flag is enabled."""

    if (
        not settings.document_lifecycle_table_name
        or not settings.document_bucket
        or not settings.aws_account_id
    ):
        raise ValueError("Durable ingestion worker configuration is incomplete.")
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("Durable ingestion worker dependencies are unavailable.") from exc
    session = boto3.Session(region_name=settings.aws_region)
    config = BotocoreConfig(
        connect_timeout=settings.bedrock_connect_timeout_seconds,
        read_timeout=settings.bedrock_read_timeout_seconds,
        retries={"mode": "standard", "total_max_attempts": 1},
    )
    dynamodb = session.client("dynamodb", region_name=settings.aws_region, config=config)
    s3 = session.client("s3", region_name=settings.aws_region, config=config)
    documents = DirectKnowledgeBaseDocumentService(
        settings=settings,
        client=create_direct_bedrock_agent_client(
            settings,
            session_factory=lambda **_: session,
        ),
    )
    return DurableIngestionWorker(
        repository=IngestionWorkRepository(
            client=dynamodb,
            table_name=settings.document_lifecycle_table_name,
        ),
        source_preparer=ImmutableSourcePreparer(
            client=s3,
            bucket_name=settings.document_bucket,
            account_id=settings.aws_account_id,
            settings=settings,
        ),
        documents=documents,
        settings=settings,
    )


def _create_deletion_worker(settings: Settings) -> DeletionWorker:
    import boto3

    session = boto3.Session(region_name=settings.aws_region)
    config = BotocoreConfig(connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 1})
    return DeletionWorker(
        ddb=session.client("dynamodb", config=config),
        s3=session.client("s3", config=config),
        bedrock=session.client("bedrock-agent", config=config),
        retrieval=session.client("bedrock-agent-runtime", config=config),
        table=settings.document_lifecycle_table_name,
        bucket=settings.document_bucket,
        account=settings.aws_account_id,
        kb=settings.knowledge_base_id,
        data_source=settings.knowledge_base_data_source_id,
    )
