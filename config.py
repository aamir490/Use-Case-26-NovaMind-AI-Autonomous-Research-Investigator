"""Typed local configuration for NovaMind Phase 0."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final


def _csv(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def _bounded_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime limits are deliberately conservative until AWS controls exist."""

    cors_origins: tuple[str, ...] = ("http://localhost:8000",)
    max_topic_length: int = 500
    max_research_steps: int = 8
    max_search_results: int = 5
    max_tool_output_chars: int = 4_000
    max_webpage_bytes: int = 1_000_000
    connect_timeout_seconds: int = 3
    read_timeout_seconds: int = 8
    enable_webpage_fetch: bool = False
    approved_research_hosts: tuple[str, ...] = ()
    aws_region: str = "us-east-1"
    bedrock_model_id: str = ""
    bedrock_temperature: float = 0.1
    bedrock_max_tokens: int = 2_048
    bedrock_connect_timeout_seconds: int = 3
    bedrock_read_timeout_seconds: int = 25
    bedrock_max_attempts: int = 2
    model_retry_attempts: int = 2
    model_retry_initial_delay_seconds: int = 1
    model_retry_max_delay_seconds: int = 2
    max_agent_turns: int = 8
    max_total_tokens: int = 8_192
    max_output_tokens: int = 2_048
    max_evidence_agent_turns: int = 1
    max_evidence_total_tokens: int = 1_024
    max_evidence_output_tokens: int = 256
    rag_enabled: bool = False
    knowledge_base_id: str = ""
    rag_max_results: int = 5
    rag_max_query_chars: int = 1_000
    rag_max_context_chars: int = 12_000
    ingestion_enabled: bool = False
    durable_ingestion_worker_enabled: bool = False
    ingestion_worker_batch_size: int = 5
    ingestion_worker_lease_seconds: int = 90
    ingestion_worker_max_attempts: int = 3
    ingestion_worker_retry_delay_seconds: int = 30
    ingestion_worker_indexing_deadline_seconds: int = 900
    ingestion_worker_min_remaining_millis: int = 10_000
    document_bucket: str = ""
    aws_account_id: str = ""
    document_prefix: str = "novamind-documents"
    knowledge_base_data_source_id: str = ""
    max_document_bytes: int = 10_000_000
    allowed_document_formats: tuple[str, ...] = ("pdf", "docx", "txt", "md")
    metadata_max_bytes: int = 10_000
    s3_server_side_encryption: str = "AES256"
    s3_kms_key_id: str = ""
    agentic_rag_enabled: bool = False
    rag_max_tool_calls: int = 3
    rag_max_passage_chars: int = 4_000
    agentcore_enabled: bool = False
    agentcore_runtime_arn: str = ""
    agentcore_invocation_timeout_seconds: int = 20
    agentcore_execution_timeout_seconds: int = 18
    agentcore_max_response_bytes: int = 1_000_000
    auth_enabled: bool = False
    cognito_region: str = "us-east-1"
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    cognito_issuer: str = ""
    cognito_jwt_algorithm: str = "RS256"
    cognito_user_group: str = "User"
    cognito_admin_group: str = "Admin"
    cognito_jwks_refresh_enabled: bool = False
    cognito_jwks_timeout_seconds: int = 3
    cognito_jwks_cache_seconds: int = 3_600
    cognito_jwks_min_refresh_seconds: int = 60
    cognito_jwks_max_keys: int = 10
    cognito_jwks_max_bytes: int = 131_072
    membership_table_name: str = ""
    document_lifecycle_table_name: str = ""

    @classmethod
    def from_environment(cls) -> Settings:
        return cls(
            cors_origins=_csv("NOVAMIND_CORS_ORIGINS", ("http://localhost:8000",)),
            max_topic_length=_bounded_int("NOVAMIND_MAX_TOPIC_LENGTH", 500, 1, 4_000),
            max_research_steps=_bounded_int("NOVAMIND_MAX_RESEARCH_STEPS", 8, 1, 15),
            max_search_results=_bounded_int("NOVAMIND_MAX_SEARCH_RESULTS", 5, 1, 10),
            max_tool_output_chars=_bounded_int(
                "NOVAMIND_MAX_TOOL_OUTPUT_CHARS",
                4_000,
                256,
                20_000,
            ),
            max_webpage_bytes=_bounded_int(
                "NOVAMIND_MAX_WEBPAGE_BYTES",
                1_000_000,
                1_024,
                5_000_000,
            ),
            connect_timeout_seconds=_bounded_int(
                "NOVAMIND_CONNECT_TIMEOUT_SECONDS",
                3,
                1,
                15,
            ),
            read_timeout_seconds=_bounded_int(
                "NOVAMIND_READ_TIMEOUT_SECONDS",
                8,
                1,
                30,
            ),
            enable_webpage_fetch=(os.getenv("NOVAMIND_ENABLE_WEBPAGE_FETCH", "false").lower() == "true"),
            approved_research_hosts=_csv("NOVAMIND_APPROVED_RESEARCH_HOSTS", ()),
            aws_region=os.getenv("NOVAMIND_AWS_REGION", "us-east-1").strip() or "us-east-1",
            bedrock_model_id=os.getenv("NOVAMIND_BEDROCK_MODEL_ID", "").strip(),
            bedrock_temperature=_bounded_float(
                "NOVAMIND_BEDROCK_TEMPERATURE",
                0.1,
                0.0,
                1.0,
            ),
            bedrock_max_tokens=_bounded_int(
                "NOVAMIND_BEDROCK_MAX_TOKENS",
                2_048,
                256,
                8_192,
            ),
            bedrock_connect_timeout_seconds=_bounded_int(
                "NOVAMIND_BEDROCK_CONNECT_TIMEOUT_SECONDS",
                3,
                1,
                10,
            ),
            bedrock_read_timeout_seconds=_bounded_int(
                "NOVAMIND_BEDROCK_READ_TIMEOUT_SECONDS",
                25,
                1,
                60,
            ),
            bedrock_max_attempts=_bounded_int("NOVAMIND_BEDROCK_MAX_ATTEMPTS", 2, 1, 3),
            model_retry_attempts=_bounded_int("NOVAMIND_MODEL_RETRY_ATTEMPTS", 2, 1, 3),
            model_retry_initial_delay_seconds=_bounded_int(
                "NOVAMIND_MODEL_RETRY_INITIAL_DELAY_SECONDS", 1, 1, 5
            ),
            model_retry_max_delay_seconds=_bounded_int("NOVAMIND_MODEL_RETRY_MAX_DELAY_SECONDS", 2, 1, 10),
            max_agent_turns=_bounded_int("NOVAMIND_MAX_AGENT_TURNS", 8, 1, 50),
            max_total_tokens=_bounded_int(
                "NOVAMIND_MAX_TOTAL_TOKENS",
                8_192,
                256,
                100_000,
            ),
            max_output_tokens=_bounded_int(
                "NOVAMIND_MAX_OUTPUT_TOKENS",
                2_048,
                64,
                16_384,
            ),
            max_evidence_agent_turns=_bounded_int(
                "NOVAMIND_MAX_EVIDENCE_AGENT_TURNS",
                1,
                1,
                10,
            ),
            max_evidence_total_tokens=_bounded_int(
                "NOVAMIND_MAX_EVIDENCE_TOTAL_TOKENS",
                1_024,
                128,
                20_000,
            ),
            max_evidence_output_tokens=_bounded_int(
                "NOVAMIND_MAX_EVIDENCE_OUTPUT_TOKENS",
                256,
                32,
                4_096,
            ),
            rag_enabled=os.getenv("NOVAMIND_RAG_ENABLED", "false").lower() == "true",
            knowledge_base_id=os.getenv("NOVAMIND_KNOWLEDGE_BASE_ID", "").strip(),
            rag_max_results=_bounded_int("NOVAMIND_RAG_MAX_RESULTS", 5, 1, 20),
            rag_max_query_chars=_bounded_int(
                "NOVAMIND_RAG_MAX_QUERY_CHARS",
                1_000,
                1,
                4_000,
            ),
            rag_max_context_chars=_bounded_int(
                "NOVAMIND_RAG_MAX_CONTEXT_CHARS",
                12_000,
                256,
                50_000,
            ),
            ingestion_enabled=os.getenv("NOVAMIND_INGESTION_ENABLED", "false").lower() == "true",
            durable_ingestion_worker_enabled=(
                os.getenv("NOVAMIND_DURABLE_INGESTION_WORKER_ENABLED", "false").lower() == "true"
            ),
            ingestion_worker_batch_size=_bounded_int("NOVAMIND_INGESTION_WORKER_BATCH_SIZE", 5, 1, 20),
            ingestion_worker_lease_seconds=_bounded_int(
                "NOVAMIND_INGESTION_WORKER_LEASE_SECONDS", 90, 30, 900
            ),
            ingestion_worker_max_attempts=_bounded_int("NOVAMIND_INGESTION_WORKER_MAX_ATTEMPTS", 3, 1, 10),
            ingestion_worker_retry_delay_seconds=_bounded_int(
                "NOVAMIND_INGESTION_WORKER_RETRY_DELAY_SECONDS", 30, 5, 3_600
            ),
            ingestion_worker_indexing_deadline_seconds=_bounded_int(
                "NOVAMIND_INGESTION_WORKER_INDEXING_DEADLINE_SECONDS", 900, 60, 3_600
            ),
            ingestion_worker_min_remaining_millis=_bounded_int(
                "NOVAMIND_INGESTION_WORKER_MIN_REMAINING_MILLIS",
                10_000,
                1_000,
                60_000,
            ),
            document_bucket=os.getenv("NOVAMIND_DOCUMENT_BUCKET", "").strip(),
            aws_account_id=os.getenv("NOVAMIND_AWS_ACCOUNT_ID", "").strip(),
            document_prefix=os.getenv(
                "NOVAMIND_DOCUMENT_PREFIX",
                "novamind-documents",
            ).strip()
            or "novamind-documents",
            knowledge_base_data_source_id=os.getenv(
                "NOVAMIND_KNOWLEDGE_BASE_DATA_SOURCE_ID",
                "",
            ).strip(),
            max_document_bytes=_bounded_int(
                "NOVAMIND_MAX_DOCUMENT_BYTES",
                10_000_000,
                1_024,
                50_000_000,
            ),
            allowed_document_formats=_csv(
                "NOVAMIND_ALLOWED_DOCUMENT_FORMATS",
                ("pdf", "docx", "txt", "md"),
            ),
            metadata_max_bytes=_bounded_int(
                "NOVAMIND_METADATA_MAX_BYTES",
                10_000,
                1_024,
                100_000,
            ),
            s3_server_side_encryption=os.getenv(
                "NOVAMIND_S3_SERVER_SIDE_ENCRYPTION",
                "AES256",
            ).strip()
            or "AES256",
            s3_kms_key_id=os.getenv("NOVAMIND_S3_KMS_KEY_ID", "").strip(),
            agentic_rag_enabled=(os.getenv("NOVAMIND_AGENTIC_RAG_ENABLED", "false").lower() == "true"),
            rag_max_tool_calls=_bounded_int(
                "NOVAMIND_RAG_MAX_TOOL_CALLS",
                3,
                1,
                10,
            ),
            rag_max_passage_chars=_bounded_int(
                "NOVAMIND_RAG_MAX_PASSAGE_CHARS",
                4_000,
                256,
                12_000,
            ),
            agentcore_enabled=(os.getenv("NOVAMIND_AGENTCORE_ENABLED", "false").lower() == "true"),
            agentcore_runtime_arn=os.getenv("NOVAMIND_AGENTCORE_RUNTIME_ARN", "").strip(),
            agentcore_invocation_timeout_seconds=_bounded_int(
                "NOVAMIND_AGENTCORE_INVOCATION_TIMEOUT_SECONDS",
                20,
                5,
                25,
            ),
            agentcore_execution_timeout_seconds=_bounded_int(
                "NOVAMIND_AGENTCORE_EXECUTION_TIMEOUT_SECONDS",
                18,
                5,
                24,
            ),
            agentcore_max_response_bytes=_bounded_int(
                "NOVAMIND_AGENTCORE_MAX_RESPONSE_BYTES",
                1_000_000,
                1_024,
                6_000_000,
            ),
            auth_enabled=os.getenv("NOVAMIND_AUTH_ENABLED", "false").lower() == "true",
            cognito_region=os.getenv("NOVAMIND_COGNITO_REGION", "us-east-1").strip(),
            cognito_user_pool_id=os.getenv("NOVAMIND_COGNITO_USER_POOL_ID", "").strip(),
            cognito_app_client_id=os.getenv("NOVAMIND_COGNITO_APP_CLIENT_ID", "").strip(),
            cognito_issuer=os.getenv("NOVAMIND_COGNITO_ISSUER", "").strip(),
            cognito_jwt_algorithm=os.getenv("NOVAMIND_COGNITO_JWT_ALGORITHM", "RS256").strip(),
            cognito_user_group=os.getenv("NOVAMIND_COGNITO_USER_GROUP", "User").strip(),
            cognito_admin_group=os.getenv("NOVAMIND_COGNITO_ADMIN_GROUP", "Admin").strip(),
            cognito_jwks_refresh_enabled=(
                os.getenv("NOVAMIND_COGNITO_JWKS_REFRESH_ENABLED", "false").lower() == "true"
            ),
            cognito_jwks_timeout_seconds=_bounded_int(
                "NOVAMIND_COGNITO_JWKS_TIMEOUT_SECONDS",
                3,
                1,
                15,
            ),
            cognito_jwks_cache_seconds=_bounded_int(
                "NOVAMIND_COGNITO_JWKS_CACHE_SECONDS",
                3_600,
                60,
                86_400,
            ),
            cognito_jwks_min_refresh_seconds=_bounded_int(
                "NOVAMIND_COGNITO_JWKS_MIN_REFRESH_SECONDS",
                60,
                1,
                3_600,
            ),
            cognito_jwks_max_keys=_bounded_int("NOVAMIND_COGNITO_JWKS_MAX_KEYS", 10, 1, 50),
            cognito_jwks_max_bytes=_bounded_int(
                "NOVAMIND_COGNITO_JWKS_MAX_BYTES",
                131_072,
                1_024,
                1_048_576,
            ),
            membership_table_name=os.getenv("NOVAMIND_MEMBERSHIP_TABLE_NAME", "").strip(),
            document_lifecycle_table_name=os.getenv(
                "NOVAMIND_DOCUMENT_LIFECYCLE_TABLE_NAME",
                "",
            ).strip(),
        )


SETTINGS: Final[Settings] = Settings.from_environment()
