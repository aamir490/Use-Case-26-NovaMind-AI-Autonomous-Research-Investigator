"""Offline contracts for the isolated Phase D2 smoke infrastructure."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "infra" / "cloudformation" / "phase-d2" / "novamind-aiagent-smoke-dev.yaml"
SMOKE_FRONTEND = PROJECT_ROOT / "frontend" / "smoke"


def _template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def test_d2_template_isolated_and_approval_gated() -> None:
    template = _template()

    for required in (
        'AWSTemplateFormatVersion: "2010-09-09"',
        "DeploymentApproval:",
        "D2-APPROVED",
        "IsApproved:",
        "ProjectPrefix:",
        "Environment:",
        "ai-agent-novamind",
        "Condition: IsApproved",
    ):
        assert required in template

    assert TEMPLATE_PATH.parent.name == "phase-d2"
    assert "phase4b4" not in template.lower()
    assert "novamind-crp" not in template.lower()


def test_d2_template_contains_private_s3_and_cloudfront_oac_controls() -> None:
    template = _template()

    for required in (
        "AWS::S3::Bucket",
        "BucketEncryption:",
        "SSEAlgorithm: AES256",
        "OwnershipControls:",
        "ObjectOwnership: BucketOwnerEnforced",
        "PublicAccessBlockConfiguration:",
        "BlockPublicAcls: true",
        "BlockPublicPolicy: true",
        "IgnorePublicAcls: true",
        "RestrictPublicBuckets: true",
        "AWS::CloudFront::OriginAccessControl",
        "OriginAccessControlOriginType: s3",
        "SigningBehavior: always",
        "SigningProtocol: sigv4",
        "OriginAccessControlId:",
        "cloudfront.amazonaws.com",
        "AWS:SourceArn:",
        "s3:GetObject",
    ):
        assert required in template

    assert "s3:ListBucket" not in template
    assert "PublicRead" not in template
    assert "WebsiteConfiguration" not in template
    assert 'OriginAccessIdentity: ""' in template


def test_d2_template_exposes_only_health_route_and_scoped_lambda_invoke() -> None:
    template = _template()

    for required in (
        "AWS::ApiGatewayV2::Api",
        "ProtocolType: HTTP",
        "AWS::ApiGatewayV2::Integration",
        'PayloadFormatVersion: "2.0"',
        "AWS::ApiGatewayV2::Route",
        "RouteKey: GET /health",
        "AWS::ApiGatewayV2::Stage",
        "StageName: $default",
        "AWS::Lambda::Function",
        "Runtime: python3.12",
        "Handler: lambda_health_handler.handler",
        "AWS::Lambda::Permission",
        "Principal: apigateway.amazonaws.com",
        "SourceAccount: !Ref AWS::AccountId",
        "SourceArn: !Sub arn:${AWS::Partition}:execute-api:",
        "/*/GET/health",
    ):
        assert required in template

    assert "GET /{proxy+}" not in template
    assert "$default" not in template.split("HealthStage:", 1)[0]
    for forbidden in ("/private/", "/research", "/chat", "/auth/", "Bedrock", "Cognito", "DynamoDB"):
        assert forbidden not in template


def test_d2_template_uses_least_privilege_health_role_and_bounded_logs() -> None:
    template = _template()

    assert "AWS::IAM::Role" in template
    assert "lambda.amazonaws.com" in template
    assert "HealthFunctionLogsOnly" in template
    assert "logs:CreateLogGroup" not in template
    assert "logs:CreateLogStream" in template
    assert "logs:PutLogEvents" in template
    assert "logs:DeleteLogGroup" not in template
    assert "s3:" not in template.split("HealthFunctionRole:", 1)[1].split("HealthFunctionLogGroup:", 1)[0]
    assert "RetentionInDays: !Ref LogRetentionInDays" in template
    assert "AllowedValues:" in template
    health_function = template.split("  HealthFunction:\n", 1)[1].split("  HealthApi:\n", 1)[0]
    assert "ReservedConcurrentExecutions:" not in health_function
    assert "Timeout: 3" in template


def test_d2_template_references_external_verified_artifact_without_embedding_credentials() -> None:
    template = _template()

    for required in (
        "ArtifactBucketName:",
        "HealthArtifactS3Key:",
        "HealthArtifactS3ObjectVersion:",
        "S3Bucket: !Ref ArtifactBucketName",
        "S3Key: !Ref HealthArtifactS3Key",
        "S3ObjectVersion: !If",
        "HasArtifactVersion:",
    ):
        assert required in template

    for forbidden in ("AKIA", "aws_secret_access_key", "PrivateKey", "sha256:"):
        assert forbidden.lower() not in template.lower()


def test_d2_health_artifact_version_pattern_accepts_valid_s3_versions() -> None:
    parameter = (
        _template().split("  HealthArtifactS3ObjectVersion:\n", 1)[1].split("  LogRetentionInDays:\n", 1)[0]
    )
    pattern_match = re.search(r'(?m)^    AllowedPattern: "([^"]+)"$', parameter)
    assert pattern_match is not None
    pattern = re.compile(pattern_match.group(1))

    assert pattern.fullmatch("k7BBlBkefuervQC5.J0h8yOLGdsop.KC")
    assert pattern.fullmatch("")
    assert pattern.fullmatch("a" * 1024)
    for invalid in (" ", "invalid version", "invalid?", "a" * 1025):
        assert pattern.fullmatch(invalid) is None


def test_d2_smoke_frontend_inventory_is_complete_and_unprotected() -> None:
    index = SMOKE_FRONTEND / "index.html"
    stylesheet = SMOKE_FRONTEND / "style.css"
    logo = PROJECT_ROOT / "frontend" / "assets" / "novamind-logo.png"
    document = index.read_text(encoding="utf-8").lower()

    assert index.is_file()
    assert stylesheet.is_file()
    assert logo.is_file()
    assert "../assets/novamind-logo.png" in document
    assert "limited deployment preview" in document
    assert "<script" not in document
    for forbidden in ("/private/", "/auth/", "/research", "fetch(", "bedrock", "cognito"):
        assert forbidden not in document


def test_d2_template_does_not_add_unnecessary_billable_infrastructure() -> None:
    template = _template().lower()

    for forbidden in (
        "natgateway",
        "elasticloadbalancing",
        "rds::",
        "ecs::",
        "eks::",
        "bedrock",
        "dynamodb",
        "opensearch",
        "cognito",
        "wafv2",
        "acm::certificate",
    ):
        assert forbidden not in template


def test_d2_security_boundaries_are_explicit():
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    documentation = (PROJECT_ROOT / "docs" / "phase4c1" / "PHASED2_MINIMAL_AWS_INFRASTRUCTURE.md").read_text(
        encoding="utf-8"
    )

    assert "CloudFrontDefaultCertificate: true" in template
    assert "MinimumProtocolVersion" not in template
    assert "logs:CreateLogGroup" not in template
    assert "logs:CreateLogStream" in template
    assert "logs:PutLogEvents" in template
    logging_section = template.split("HealthFunctionRole:", 1)[1].split("HealthFunctionLogGroup:", 1)[0]
    assert "!GetAtt HealthFunctionLogGroup.Arn" in logging_section
    assert "HealthFunctionLogGroup.Arn}:*" not in logging_section
    assert "ArtifactBucketName:" in template
    artifact_parameter = template.split("ArtifactBucketName:", 1)[1].split("HealthArtifactS3Key:", 1)[0]
    assert "Default:" not in artifact_parameter
    assert 'AllowedPattern: "^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$"' in artifact_parameter
    assert "^$|" not in artifact_parameter
    assert "Default: ai-agent-novamind" in template
    assert "^ai-agent-novamind$" in template
    assert "ai-agent-novamind-frontend-357001292388-dev" in template
    assert "lambda/ai-agent-novamind-health-dev.zip" in template
    assert "novamind-aiagent" not in template
    for tag in ("Project", "Environment", "Application", "ManagedBy", "Phase", "Purpose"):
        assert f"Key: {tag}" in template

    resource_section = template.split("Resources:", 1)[1].split("Outputs:", 1)[0]
    assert "Condition: IsApproved" in resource_section
    resource_lines = resource_section.splitlines()
    resource_indexes = [
        index
        for index, line in enumerate(resource_lines)
        if line.startswith("  ") and not line.startswith("    ") and line.endswith(":")
    ]
    assert resource_indexes
    for position, index in enumerate(resource_indexes):
        end = resource_indexes[position + 1] if position + 1 < len(resource_indexes) else len(resource_lines)
        resource_block = resource_lines[index:end]
        assert "    Condition: IsApproved" in resource_block

    for route in ("/private/", "/admin/", "/documents", "/research", "/chat"):
        assert route not in template

    assert "CAPABILITY_NAMED_IAM" in documentation
    assert "D2-APPROVED" in documentation
    assert "parameter guard" in documentation
    assert "nonempty S3 bucket" in documentation
    assert "exact smoke-test bucket" in documentation
    assert "external artifact bucket" in documentation
    assert "cfn-lint" in documentation
