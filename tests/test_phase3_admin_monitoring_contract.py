"""Offline CloudFormation contract for Phase 1 Admin monitoring."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = (
    PROJECT_ROOT / "infra" / "cloudformation" / "phase3" / "ai-agent-novamind-application-dev.yaml"
)


def _template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _resource_block(template: str, logical_id: str) -> str:
    lines = template.splitlines()
    start = lines.index(f"  {logical_id}:")
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if lines[index].startswith("  ") and not lines[index].startswith("    ")
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


def test_admin_monitoring_routes_require_the_existing_jwt_authorizer() -> None:
    template = _template()

    for logical_id, route_key in (
        ("AdminStatusRoute", "GET /private/admin/status"),
        ("AdminResearchMetricsRoute", "GET /private/admin/research-metrics"),
    ):
        section = _resource_block(template, logical_id)
        assert f"RouteKey: {route_key}" in section
        assert "AuthorizationType: JWT" in section
        assert "AuthorizerId: !Ref CognitoJwtAuthorizer" in section

    for route_key in (
        "OPTIONS /private/admin/status",
        "OPTIONS /private/admin/research-metrics",
    ):
        assert f"RouteKey: {route_key}" in template


def test_monitoring_iam_is_scoped_and_ingestion_mutations_are_absent() -> None:
    template = _template()

    assert "dynamodb:DescribeTable" in template
    assert "bedrock:GetKnowledgeBase" in template
    assert "cloudwatch:GetMetricData" in template
    assert "cloudwatch:PutMetricData" in template
    assert "cloudwatch:namespace: NovaMindAI/Research" in template
    assert "bedrock:StartIngestionJob" not in template
    assert "dynamodb:UpdateItem" not in template
    assert "dynamodb:PutItem" not in template


def test_admin_lambda_permissions_are_bound_to_each_exact_route() -> None:
    template = _template()

    for path in (
        "GET/private/admin/status",
        "OPTIONS/private/admin/status",
        "GET/private/admin/research-metrics",
        "OPTIONS/private/admin/research-metrics",
    ):
        assert f"${{ApplicationApi}}/*/{path}" in template
