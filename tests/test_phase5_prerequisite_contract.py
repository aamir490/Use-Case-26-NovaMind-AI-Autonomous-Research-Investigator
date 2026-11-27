"""Offline contracts for the separately approval-gated Phase 5 prerequisites."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PREREQUISITE_TEMPLATE = (
    PROJECT_ROOT / "infra" / "cloudformation" / "phase5" / "ai-agent-novamind-prerequisites-dev.yaml"
)
APPLICATION_TEMPLATE = (
    PROJECT_ROOT / "infra" / "cloudformation" / "phase3" / "ai-agent-novamind-application-dev.yaml"
)


def _template() -> str:
    return PREREQUISITE_TEMPLATE.read_text(encoding="utf-8")


def test_phase5_prerequisites_are_isolated_and_approval_gated() -> None:
    template = _template()
    resources = template.split("Resources:\n", 1)[1].split("\nOutputs:", 1)[0]

    assert "PREREQUISITES-APPROVED" in template
    assert "IsApproved: !Equals [!Ref DeploymentApproval, PREREQUISITES-APPROVED]" in template
    assert resources.count("    Condition: IsApproved") == 8
    assert "Default: ai-agent-novamind" in template
    assert "AWS::Bedrock::KnowledgeBase" not in template
    assert "AWS::S3Vectors::" not in template


def test_phase5_cognito_contract_uses_short_lived_revocable_public_client_tokens() -> None:
    template = _template()

    for required in (
        "AWS::Cognito::UserPool",
        "AWS::Cognito::UserPoolClient",
        "AWS::Cognito::UserPoolGroup",
        "GroupName: User",
        "GroupName: Admin",
        "GenerateSecret: false",
        "PreventUserExistenceErrors: ENABLED",
        "EnableTokenRevocation: true",
        "AccessTokenValidity: 60",
        "ALLOW_USER_SRP_AUTH",
        "ALLOW_REFRESH_TOKEN_AUTH",
        "MinimumLength: 12",
    ):
        assert required in template
    assert "ALLOW_ADMIN_USER_PASSWORD_AUTH" not in template
    assert "AWS::Cognito::UserPoolUser" not in template


def test_phase5_authoritative_tables_match_runtime_repository_keys() -> None:
    template = _template()

    for required in (
        "TableName: !Sub ${ProjectPrefix}-memberships-${Environment}",
        "AttributeName: pk",
        "AttributeName: sk",
        "TableName: !Sub ${ProjectPrefix}-documents-${Environment}",
        "AttributeName: document_id",
        "BillingMode: PAY_PER_REQUEST",
        "SSEEnabled: true",
        "PointInTimeRecoveryEnabled: true",
        "DeletionPolicy: Retain",
        "UpdateReplacePolicy: Retain",
    ):
        assert required in template


def test_phase5_document_bucket_is_private_and_phase3_parameter_compatible() -> None:
    template = _template()
    application = APPLICATION_TEMPLATE.read_text(encoding="utf-8")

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
        "CognitoUserPoolId:",
        "CognitoAppClientId:",
        "MembershipTableName:",
        "DocumentLifecycleTableName:",
    ):
        assert required in template
    for parameter in (
        "CognitoUserPoolId:",
        "CognitoAppClientId:",
        "MembershipTableName:",
        "DocumentLifecycleTableName:",
    ):
        assert parameter in application
