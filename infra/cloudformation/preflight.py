"""Pure offline deployment-safety contract used by Phase 4B1 tests."""

from __future__ import annotations

from dataclasses import dataclass

EXPECTED_PROJECT_PREFIX = "ai-agent-novamind"
EXPECTED_PROFILE = "novamind"
EXPECTED_REGION = "us-east-1"
EXPECTED_ACCOUNT_ID = "357001292388"
VALID_ENVIRONMENTS = frozenset({"dev", "staging", "prod"})
LEGACY_MARKERS = ("novamind-crp", "customer-resolution", "customer resolution")


@dataclass(frozen=True, slots=True)
class PreflightConfig:
    project_prefix: str
    environment: str
    profile: str
    region: str
    account_id: str
    deployment_approval: str
    authentication_enabled: bool
    proposed_billable_resources: tuple[str, ...] = ()
    resource_references: tuple[str, ...] = ()


class PreflightValidationError(ValueError):
    """An offline deployment contract is incomplete or unsafe."""


def validate_offline(config: PreflightConfig) -> None:
    """Validate static intent only; this never establishes AWS caller identity."""
    required = (
        config.project_prefix,
        config.environment,
        config.profile,
        config.region,
        config.account_id,
    )
    if not all(isinstance(value, str) and value.strip() for value in required):
        raise PreflightValidationError("Required deployment values are missing.")
    if config.project_prefix != EXPECTED_PROJECT_PREFIX:
        raise PreflightValidationError("Unexpected project prefix.")
    if config.environment not in VALID_ENVIRONMENTS:
        raise PreflightValidationError("Unexpected environment.")
    if config.profile != EXPECTED_PROFILE:
        raise PreflightValidationError("Unexpected AWS profile.")
    if config.region != EXPECTED_REGION:
        raise PreflightValidationError("Unexpected AWS region.")
    if config.account_id != EXPECTED_ACCOUNT_ID or not config.account_id.isdecimal():
        raise PreflightValidationError("Unexpected AWS account identifier.")
    if config.environment == "prod" and not config.authentication_enabled:
        raise PreflightValidationError("Production requires authentication enabled.")
    if not all(isinstance(reference, str) and reference.strip() for reference in config.resource_references):
        raise PreflightValidationError("Invalid resource reference.")
    if any(
        marker in reference.lower() for reference in config.resource_references for marker in LEGACY_MARKERS
    ):
        raise PreflightValidationError("Legacy project resource reference is prohibited.")
    if not all(
        isinstance(resource, str) and resource.strip() for resource in config.proposed_billable_resources
    ):
        raise PreflightValidationError("Invalid billable resource declaration.")
    if config.proposed_billable_resources and not config.deployment_approval.strip():
        raise PreflightValidationError("Billable resources require deployment approval.")
