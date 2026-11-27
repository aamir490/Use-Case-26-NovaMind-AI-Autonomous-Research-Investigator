"""Static offline checks for Phase 4B4 backend and frontend design scaffolds."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PROJECT_ROOT / "infra" / "cloudformation" / "templates"
POLICY_DIR = PROJECT_ROOT / "infra" / "cloudformation" / "policies"
TEMPLATES = (
    "phase4b4-backend-nondeployable.yaml",
    "phase4b4-httpapi-nondeployable.yaml",
    "phase4b4-frontend-nondeployable.yaml",
    "phase4b4-observability-nondeployable.yaml",
)


def _template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def test_phase4b4_templates_are_blocked_and_project_isolated() -> None:
    for name in TEMPLATES:
        template = _template(name)
        assert "NOT APPROVED FOR AWS DEPLOYMENT" in template
        assert "Phase4B4NonDeployable" in template
        assert "phase4b4-nondeployable" in template
        assert "Default: novamind-aiagent" in template
        assert "AWSRegion:" in template
        assert "AWSAccountId:" in template
        assert "DeploymentApproval:" in template
        assert "AuthenticationEnabled:" in template
        assert "novamind-crp" not in template.lower()
        assert "customer-resolution" not in template.lower()


def test_lambda_design_has_runtime_security_and_adapter_gates() -> None:
    template = _template("phase4b4-backend-nondeployable.yaml")

    for required in (
        "AWS::Lambda::Function",
        "AWS::IAM::Role",
        "AWS::Logs::LogGroup",
        'LambdaRuntime: "python3.12"',
        "Authentication enabled",
        "ReservedConcurrencyContract",
        "FastAPI-to-Lambda adapter",
        "no public Function URL",
    ):
        assert required in template
    assert "ManagedPolicyArns:" not in template
    assert "arn:aws:iam::aws:policy/AdministratorAccess" not in template
    assert 'Action: "*"' not in template
    assert 'Resource: "*"' not in template
    assert "AWS::Lambda::Url" not in template


def test_http_api_design_protects_sensitive_routes_and_documents_limits() -> None:
    template = _template("phase4b4-httpapi-nondeployable.yaml")

    for required in (
        "AWS::ApiGatewayV2::Api",
        "AWS::ApiGatewayV2::Integration",
        "AWS::ApiGatewayV2::Authorizer",
        "AWS::ApiGatewayV2::Route",
        "GET /health",
        "POST /private/research",
        "POST /private/documents",
        "GET /private/admin/status",
        "POST /chat",
        "GET /research",
        "30-second integration timeout",
        "not a response-streaming solution",
        "FastAPI retains token and membership validation",
    ):
        assert required in template


def test_frontend_design_blocks_public_bucket_access_and_requires_oac() -> None:
    template = _template("phase4b4-frontend-nondeployable.yaml")

    for required in (
        "AWS::S3::Bucket",
        "AWS::CloudFront::OriginAccessControl",
        "AWS::CloudFront::Distribution",
        "AWS::S3::BucketPolicy",
        "Separate static frontend bucket",
        "Block all public access",
        "CloudFront OAC is the sole read path",
        "HTTPS-only viewer policy",
    ):
        assert required in template
    assert "PublicRead" not in template


def test_observability_design_requires_finite_retention_and_redaction() -> None:
    template = _template("phase4b4-observability-nondeployable.yaml")

    for required in (
        "LogGroupReference",
        "AWS::CloudWatch::Alarm",
        "finite retention",
        "API 4xx/5xx",
        "Lambda errors/throttles",
        "Bedrock usage",
        "Never emit JWTs",
    ):
        assert required in template


def test_phase4b4_design_documents_no_deployment_execution() -> None:
    design = (POLICY_DIR / "PHASE4B4_BACKEND_FRONTEND_DESIGN.md").read_text(encoding="utf-8")

    for required in (
        "always-failing rules",
        "FastAPI-to-Lambda adapter",
        "30-second integration timeout",
        "asynchronous-job",
        "CloudFront Origin Access Control (OAC)",
        "Never log JWTs",
        "Rollback and teardown",
    ):
        assert required in design


def test_phase4b4_final_review_contracts_remain_fail_closed() -> None:
    templates = {
        "backend": _template("phase4b4-backend-nondeployable.yaml"),
        "httpapi": _template("phase4b4-httpapi-nondeployable.yaml"),
        "frontend": _template("phase4b4-frontend-nondeployable.yaml"),
        "observability": _template("phase4b4-observability-nondeployable.yaml"),
    }

    for template in templates.values():
        assert "Phase4B4NonDeployable" in template
        assert '!Equals ["phase4b4-nondeployable", "deployment-approved"]' in template
        assert "NOT APPROVED FOR AWS DEPLOYMENT" in template

    backend = templates["backend"]
    http_api = templates["httpapi"]
    frontend = templates["frontend"]
    observability = templates["observability"]
    design = (
        PROJECT_ROOT / "infra" / "cloudformation" / "policies" / "PHASE4B4_BACKEND_FRONTEND_DESIGN.md"
    ).read_text(encoding="utf-8")

    assert "AWS::Lambda::Permission" not in backend
    assert "AWS::Lambda::Permission" not in http_api
    assert "LogGroupOwnership" in backend
    assert "LogGroupReference" in observability
    assert "FutureApiLogGroup:" not in observability

    for required in (
        "FailClosedRouteContract",
        "Only explicitly approved GET /health is public",
        "/private/*, POST /chat, GET /research",
        "$default/catch-all",
        "AuthenticationEnabled=false cannot expose sensitive routes",
        "LambdaInvokePermissionContract",
        "apigateway.amazonaws.com lambda:InvokeFunction",
        "approved API execution ARN",
        "no unrestricted cross-account invocation",
    ):
        assert required in http_api or required in design

    for required in (
        "S3 REST origin",
        "never use an S3 website endpoint",
        "Distribution-scoped OAC bucket policy",
        "no anonymous S3 access",
        "SPA fallback must not mask API authentication failures",
        "authenticated API responses must not receive inappropriate cache behavior",
    ):
        assert required in frontend or required in design
