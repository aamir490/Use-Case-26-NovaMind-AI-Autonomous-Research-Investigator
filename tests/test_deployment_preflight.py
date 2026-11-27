"""Deterministic offline tests for the Phase 4B1 deployment contract."""

from __future__ import annotations

import pytest

from infra.cloudformation.preflight import (
    EXPECTED_ACCOUNT_ID,
    EXPECTED_PROFILE,
    EXPECTED_PROJECT_PREFIX,
    EXPECTED_REGION,
    PreflightConfig,
    PreflightValidationError,
    validate_offline,
)


def _config(**overrides: object) -> PreflightConfig:
    values: dict[str, object] = {
        "project_prefix": EXPECTED_PROJECT_PREFIX,
        "environment": "dev",
        "profile": EXPECTED_PROFILE,
        "region": EXPECTED_REGION,
        "account_id": EXPECTED_ACCOUNT_ID,
        "deployment_approval": "",
        "authentication_enabled": False,
        "proposed_billable_resources": (),
        "resource_references": (),
    }
    values.update(overrides)
    return PreflightConfig(**values)


def test_expected_non_billable_development_contract_passes_offline() -> None:
    validate_offline(_config())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("project_prefix", "novamind-crp"),
        ("region", "us-west-2"),
        ("account_id", "000000000000"),
        ("profile", "default"),
        ("environment", "unknown"),
        ("project_prefix", ""),
    ],
)
def test_unexpected_or_missing_contract_values_fail_closed(field: str, value: str) -> None:
    with pytest.raises(PreflightValidationError):
        validate_offline(_config(**{field: value}))


def test_production_requires_authentication() -> None:
    with pytest.raises(PreflightValidationError):
        validate_offline(_config(environment="prod", authentication_enabled=False))


def test_legacy_resource_references_are_rejected() -> None:
    with pytest.raises(PreflightValidationError):
        validate_offline(_config(resource_references=("novamind-crp-api",)))


def test_billable_resources_require_explicit_approval() -> None:
    with pytest.raises(PreflightValidationError):
        validate_offline(_config(proposed_billable_resources=("KnowledgeBase",)))
    validate_offline(
        _config(
            proposed_billable_resources=("KnowledgeBase",),
            deployment_approval="CAB-1234",
        )
    )


def test_preflight_module_has_no_aws_execution_dependencies() -> None:
    import infra.cloudformation.preflight as preflight

    source = preflight.__doc__ or ""
    assert "offline" in source.lower()
    assert not hasattr(preflight, "boto3")
