"""Fail-closed Lambda runtime composition for authenticated private research."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from botocore.config import Config as BotocoreConfig

from admin_monitoring import CloudWatchAdminMonitoringService
from agentcore_invoker import AgentCoreResearchService, create_agentcore_runtime_client
from auth.dynamodb_membership import DynamoDbMembershipRepository
from auth.jwks import RequestsJwksTransport, RotatingJwksProvider
from auth.runtime_identity import authenticated_user_from_membership_record
from auth.service import AuthenticationService
from config import SETTINGS, Settings
from ingestion.document_access import DocumentAccessService
from ingestion.document_repository import DocumentRepository
from ingestion.dynamodb_lifecycle import DynamoDbLifecycleRepository
from ingestion.staging_storage import S3StagingStorage
from ingestion.upload_repository import UploadRepository
from ingestion.upload_service import SecureDocumentUploadService
from main import create_app
from rag.agentic import AgenticRagResearchService
from rag.service import CloudWatchRagTelemetry, KnowledgeBaseRetriever


class RuntimeConfigurationError(RuntimeError):
    """Required production runtime composition is absent or unsafe."""


def create_runtime_app(
    settings: Settings = SETTINGS,
    *,
    session_factory: Callable[..., Any] | None = None,
) -> Any:
    """Compose bearer authentication, membership, lifecycle, RAG and FastAPI."""

    _validate(settings)
    if session_factory is None:
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeConfigurationError("AWS runtime dependencies are unavailable.") from exc
        session_factory = boto3.Session
    try:
        session = session_factory(region_name=settings.aws_region)
        dynamodb = session.client(
            "dynamodb",
            region_name=settings.aws_region,
            config=BotocoreConfig(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
        monitoring_config = BotocoreConfig(
            connect_timeout=2,
            read_timeout=3,
            retries={"total_max_attempts": 1, "mode": "standard"},
        )
        knowledge_base = session.client(
            "bedrock-agent",
            region_name=settings.aws_region,
            config=monitoring_config,
        )
        cloudwatch = session.client(
            "cloudwatch",
            region_name=settings.aws_region,
            config=monitoring_config,
        )
        agentcore_control = (
            session.client(
                "bedrock-agentcore-control",
                region_name=settings.aws_region,
                config=monitoring_config,
            )
            if settings.agentcore_enabled
            else None
        )
    except Exception as exc:
        raise RuntimeConfigurationError("AWS runtime clients are unavailable.") from exc

    memberships = DynamoDbMembershipRepository(
        client=dynamodb,
        table_name=settings.membership_table_name,
        record_factory=lambda record: authenticated_user_from_membership_record(record, settings).membership,
    )
    authentication = AuthenticationService(
        settings=settings,
        jwks=RotatingJwksProvider(
            settings=settings,
            transport=RequestsJwksTransport(),
        ),
        memberships=memberships,
    )
    monitoring = CloudWatchAdminMonitoringService(
        settings=settings,
        dynamodb=dynamodb,
        knowledge_base=knowledge_base,
        cloudwatch=cloudwatch,
        agentcore=agentcore_control,
    )
    if settings.agentcore_enabled:
        try:
            agentcore_client = create_agentcore_runtime_client(settings, session_factory=session_factory)
            research = AgentCoreResearchService(settings=settings, client=agentcore_client)
        except Exception as exc:
            raise RuntimeConfigurationError("AgentCore runtime client is unavailable.") from exc
    else:
        try:
            retrieval_client = session.client(
                "bedrock-agent-runtime",
                region_name=settings.aws_region,
                config=BotocoreConfig(
                    connect_timeout=settings.bedrock_connect_timeout_seconds,
                    read_timeout=settings.bedrock_read_timeout_seconds,
                    retries={"total_max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
                ),
            )
        except Exception as exc:
            raise RuntimeConfigurationError("AWS retrieval client is unavailable.") from exc
        lifecycle = DynamoDbLifecycleRepository(
            client=dynamodb,
            table_name=settings.document_lifecycle_table_name,
        )
        rag_telemetry = CloudWatchRagTelemetry(cloudwatch)
        retriever = KnowledgeBaseRetriever(
            settings=settings,
            client=retrieval_client,
            lifecycle_lookup=lifecycle.get,
            telemetry=rag_telemetry,
        )
        research = AgenticRagResearchService(
            settings=settings,
            retriever=retriever,
            telemetry=rag_telemetry,
        )
    document_repository = DocumentRepository(
        client=dynamodb,
        table_name=settings.document_lifecycle_table_name,
    )

    document_upload_service = None
    document_access_service = None

    if settings.ingestion_enabled:
        if (
            not settings.document_bucket
            or len(settings.aws_account_id) != 12
            or not settings.aws_account_id.isascii()
            or not settings.aws_account_id.isdecimal()
            or settings.max_document_bytes > 3_145_728
            or settings.s3_server_side_encryption != "AES256"
        ):
            raise RuntimeConfigurationError("Private document upload is not safely configured.")

        try:
            upload_config = BotocoreConfig(
                connect_timeout=2,
                read_timeout=5,
                retries={"total_max_attempts": 1, "mode": "standard"},
            )

            upload_dynamodb = session.client(
                "dynamodb",
                region_name=settings.aws_region,
                config=upload_config,
            )

            staging_s3 = session.client(
                "s3",
                region_name=settings.aws_region,
                config=upload_config,
            )

            upload_repository = UploadRepository(
                client=upload_dynamodb,
                table_name=settings.document_lifecycle_table_name,
                durable_ingestion_work_enabled=settings.durable_ingestion_worker_enabled,
            )

            staging_storage = S3StagingStorage(
                client=staging_s3,
                bucket_name=settings.document_bucket,
                account_id=settings.aws_account_id,
            )

            document_access_service = DocumentAccessService(
                repository=document_repository,
                client=staging_s3,
                bucket_name=settings.document_bucket,
                account_id=settings.aws_account_id,
                max_bytes=settings.max_document_bytes,
            )

            document_upload_service = SecureDocumentUploadService(
                repository=upload_repository,
                storage=staging_storage,
                settings=settings,
            )

        except Exception as exc:
            raise RuntimeConfigurationError("Private document upload dependencies are unavailable.") from exc

    return create_app(
        settings,
        authentication_service=authentication,
        private_research_service=research,
        private_document_repository=document_repository,
        private_document_service=document_upload_service,
        private_document_access_service=document_access_service,
        private_monitoring_service=monitoring,
        serve_frontend=False,
        enable_api_docs=False,
    )


def _validate(settings: Settings) -> None:
    required = (
        settings.aws_region,
        settings.bedrock_model_id,
        settings.knowledge_base_id,
        settings.cognito_user_pool_id,
        settings.cognito_app_client_id,
        settings.cognito_issuer,
        settings.membership_table_name,
        settings.document_lifecycle_table_name,
    )
    if (
        not settings.auth_enabled
        or not settings.cognito_jwks_refresh_enabled
        or not settings.rag_enabled
        or not settings.agentic_rag_enabled
        or not all(isinstance(value, str) and value.strip() for value in required)
        or (settings.agentcore_enabled and not settings.agentcore_runtime_arn)
    ):
        raise RuntimeConfigurationError("Authenticated private research runtime is not configured.")
