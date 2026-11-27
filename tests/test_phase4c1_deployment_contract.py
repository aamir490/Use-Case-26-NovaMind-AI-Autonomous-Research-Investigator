"""Static checks for the existing offline deployment-safety contract."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT_PATH = PROJECT_ROOT / "infra" / "cloudformation" / "preflight.py"
POWERSHELL_PREFLIGHT_PATH = PROJECT_ROOT / "scripts" / "Test-DeploymentPreflight.ps1"
TEMPLATES_PATH = PROJECT_ROOT / "infra" / "cloudformation" / "templates"


def _read_preflight() -> str:
    return PREFLIGHT_PATH.read_text(encoding="utf-8")


def _read_powershell_preflight() -> str:
    return POWERSHELL_PREFLIGHT_PATH.read_text(encoding="utf-8")


def test_preflight_contract_preserves_expected_identity_values() -> None:
    python_preflight = _read_preflight()
    powershell_preflight = _read_powershell_preflight()
    combined = f"{python_preflight}\n{powershell_preflight}"

    for expected in ("novamind", "us-east-1", "357001292388", "ai-agent-novamind", "dev"):
        assert expected in combined


def test_preflight_contract_rejects_missing_approval_and_billable_declarations() -> None:
    preflight = _read_preflight()

    for required in (
        "deployment_approval",
        "proposed_billable_resources",
        "PreflightValidationError",
    ):
        assert required in preflight
    assert "billable" in preflight.lower()


def test_preflight_contract_rejects_cross_project_references() -> None:
    preflight = _read_preflight()

    assert "LEGACY_MARKERS" in preflight
    assert "resource_references" in preflight
    assert "Legacy project resource reference is prohibited" in preflight


def test_preflight_contract_requires_authentication_for_sensitive_deployments() -> None:
    preflight = _read_preflight()

    assert "authentication_enabled" in preflight
    assert "PreflightValidationError" in preflight


def test_phase4b_templates_retain_fixed_false_deployment_blockers() -> None:
    templates = tuple(TEMPLATES_PATH.glob("phase4b*-nondeployable.yaml"))

    assert templates
    for template_path in templates:
        template = template_path.read_text(encoding="utf-8")
        assert "NON-DEPLOYABLE" in template or "NOT APPROVED FOR AWS DEPLOYMENT" in template
        assert "Rules:" in template
        rules_section = template.split("Rules:", maxsplit=1)[1]
        fixed_false_assertion = re.search(
            r"!Equals\s*\[\s*(.+?)\s*,\s*(.+?)\s*\]",
            rules_section,
            flags=re.DOTALL,
        )
        assert fixed_false_assertion is not None
        assert fixed_false_assertion.group(1).strip() != fixed_false_assertion.group(2).strip()
        assert "Assert:" in rules_section
        assert "phase4b" in template.lower()


def test_offline_preflight_source_does_not_contain_deployment_execution_calls() -> None:
    preflight = _read_preflight().lower()
    powershell_preflight = _read_powershell_preflight().lower()

    assert "boto3" not in preflight
    assert "subprocess" not in preflight
    assert "aws cloudformation deploy" not in powershell_preflight
    assert "aws cloudformation create-stack" not in powershell_preflight
