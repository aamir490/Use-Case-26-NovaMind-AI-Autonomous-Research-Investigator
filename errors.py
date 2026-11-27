"""Safe application errors and public error contracts."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class AppError(Exception):
    code: str
    public_message: str
    status_code: int = 500


class ResearchCancelled(AppError):
    def __init__(self) -> None:
        super().__init__("research_cancelled", "Research was cancelled.", 499)


class ResearchFailed(AppError):
    def __init__(self) -> None:
        super().__init__("research_failed", "Research could not be completed.", 502)


class ProviderUnavailable(AppError):
    def __init__(self) -> None:
        super().__init__("provider_unavailable", "The research provider is unavailable.", 503)


class ModelConfigurationError(AppError):
    def __init__(self) -> None:
        super().__init__("model_not_configured", "The research model is not configured.", 503)


class StrandsCompatibilityError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "strands_sdk_incompatible",
            "The installed Strands SDK does not expose the required execution controls.",
            503,
        )


class ToolError(AppError):
    def __init__(self, code: str, public_message: str = "Research tool failed.") -> None:
        super().__init__(code, public_message, 422)
