"""Amazon Bedrock model construction for Strands Agents.

This module only constructs a Strands BedrockModel. It never invokes a model
during import or application startup and relies on the standard AWS credential
provider chain at invocation time.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from botocore.config import Config as BotocoreConfig

from config import SETTINGS, Settings
from errors import ModelConfigurationError, ProviderUnavailable


def create_bedrock_model(
    *,
    settings: Settings = SETTINGS,
    model_class: Callable[..., Any] | None = None,
) -> Any:
    """Create the supported Strands BedrockModel without invoking AWS."""
    if not settings.bedrock_model_id:
        raise ModelConfigurationError()

    if model_class is None:
        try:
            from strands.models import BedrockModel
        except ImportError as exc:
            raise ProviderUnavailable() from exc
        model_class = BedrockModel

    try:
        return model_class(
            model_id=settings.bedrock_model_id,
            region_name=settings.aws_region,
            temperature=settings.bedrock_temperature,
            max_tokens=settings.bedrock_max_tokens,
            boto_client_config=BotocoreConfig(
                connect_timeout=settings.bedrock_connect_timeout_seconds,
                read_timeout=settings.bedrock_read_timeout_seconds,
                retries={"total_max_attempts": settings.bedrock_max_attempts, "mode": "standard"},
            ),
        )
    except Exception as exc:
        raise ProviderUnavailable() from exc
