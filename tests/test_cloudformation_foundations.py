"""Static, offline checks for Phase 4B2 design-only CloudFormation templates."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PROJECT_ROOT / "infra" / "cloudformation" / "templates"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
TEMPLATE_NAMES = (
    "phase4b2-cognito-nondeployable.yaml",
    "phase4b2-memberships-nondeployable.yaml",
    "phase4b2-documents-nondeployable.yaml",
    "phase4b2-iam-nondeployable.yaml",
)


def _template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def test_phase4b2_templates_are_explicitly_non_deployable_and_isolated() -> None:
    for name in TEMPLATE_NAMES:
        template = _template(name)
        assert "NOT APPROVED FOR AWS DEPLOYMENT" in template
        assert "Phase4B2NonDeployable" in template
        assert "phase4b2-nondeployable" in template
        assert "ProjectPrefix:" in template
        assert "Default: novamind-aiagent" in template
        assert "AWSRegion:" in template
        assert "AWSAccountId:" in template
        assert "DeploymentApproval:" in template
        assert "AuthenticationEnabled:" in template
        assert "ParameterSafety:" in template
        assert "novamind-crp" not in template.lower()
        assert "customer-resolution" not in template.lower()


def test_cognito_design_has_secure_client_and_group_contracts() -> None:
    template = _template("phase4b2-cognito-nondeployable.yaml")

    for required in (
        "AWS::Cognito::UserPool",
        "AWS::Cognito::UserPoolClient",
        "AWS::Cognito::UserPoolGroup",
        "GroupName: User",
        "GroupName: Admin",
        "AutoVerifiedAttributes: [email]",
        "MinimumLength: 12",
        "RequireSymbols: true",
        "GenerateSecret: false",
        "PreventUserExistenceErrors: ENABLED",
        "EnableTokenRevocation: true",
        "ALLOW_USER_SRP_AUTH",
        "ALLOW_REFRESH_TOKEN_AUTH",
        "SOFTWARE_TOKEN_MFA",
        "UserPoolTier: ESSENTIALS",
    ):
        assert required in template
    assert "ALLOW_ADMIN_USER_PASSWORD_AUTH" not in template
    assert "AWS::Cognito::UserPoolUser" not in template
    assert "UserPoolAddOns:" not in template
    assert "AdvancedSecurityMode: AUDIT" not in template


def test_membership_table_matches_verified_issuer_subject_contract() -> None:
    template = _template("phase4b2-memberships-nondeployable.yaml")

    for required in (
        "pk=ISSUER#<issuer>; sk=SUBJECT#<verified-cognito-sub>",
        "AttributeName: pk",
        "AttributeName: sk",
        "BillingMode: PAY_PER_REQUEST",
        "SSEEnabled: true",
        "PointInTimeRecoveryEnabled: true",
        "DeletionPolicy: Retain",
        "UpdateReplacePolicy: Retain",
        "tenant_id, owner_id, status, tenant_scopes, administrative_permissions",
        "RetentionNotes:",
    ):
        assert required in template


def test_document_bucket_contract_blocks_public_access_and_requires_tls() -> None:
    template = _template("phase4b2-documents-nondeployable.yaml")

    for required in (
        "BlockPublicAcls: true",
        "BlockPublicPolicy: true",
        "IgnorePublicAcls: true",
        "RestrictPublicBuckets: true",
        "ObjectOwnership: BucketOwnerEnforced",
        "SSEAlgorithm: AES256",
        "Status: Enabled",
        "DenyInsecureTransport",
        'aws:SecureTransport: "false"',
        "tenants/<tenant_id>/owners/<owner_id>/documents/<document_id>/<filename>",
        "RetentionNotes:",
    ):
        assert required in template
    assert 'Effect: Allow\n            Principal: "*"' not in template


def test_iam_contract_is_scoped_and_defers_unreviewed_bedrock_permissions() -> None:
    template = _template("phase4b2-iam-nondeployable.yaml")

    for required in (
        "Service: lambda.amazonaws.com",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "dynamodb:GetItem",
        "dynamodb:Query",
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "DeferredIngestionPermissions",
        "TenantBoundary:",
        "LogGroupDependency:",
    ):
        assert required in template
    assert 'Action: "*"' not in template
    assert 'Resource: "*"' not in template
    assert "AdministratorAccess" not in template
    assert "bedrock:InvokeModel" not in template


def test_offline_preflight_script_contains_no_aws_execution_command() -> None:
    script = (SCRIPTS_DIR / "Test-DeploymentPreflight.ps1").read_text(encoding="utf-8").lower()

    assert "offline-read-only" in script
    assert "aws sts" not in script
    assert "aws cloudformation" not in script
    assert "new-cfnstack" not in script
    assert "update-cfnstack" not in script
    assert "remove-cfnstack" not in script
