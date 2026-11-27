"""Static offline checks for Phase 4B3 Knowledge Base design scaffolding."""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PROJECT_ROOT / "infra" / "cloudformation" / "templates"
POLICY_DIR = PROJECT_ROOT / "infra" / "cloudformation" / "policies"
TEMPLATES = (
    "phase4b3-s3vectors-nondeployable.yaml",
    "phase4b3-knowledgebase-nondeployable.yaml",
)


def _template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def test_phase4b3_inventory_is_non_deployable_and_project_isolated() -> None:
    for name in TEMPLATES:
        template = _template(name)
        assert "NOT APPROVED FOR AWS DEPLOYMENT" in template
        assert "Phase4B3NonDeployable" in template
        assert "phase4b3-nondeployable" in template
        assert "Default: novamind-aiagent" in template
        assert "AWSRegion:" in template
        assert "AWSAccountId:" in template
        assert "DeploymentApproval:" in template
        assert "AuthenticationEnabled:" in template
        assert "novamind-crp" not in template.lower()
        assert "customer-resolution" not in template.lower()


def test_s3_vectors_design_declares_resources_without_unverified_index_schema() -> None:
    template = _template("phase4b3-s3vectors-nondeployable.yaml")

    assert "AWS::S3Vectors::VectorBucket" in template
    assert "AWS::S3Vectors::Index" in template
    assert "novamind-aiagent-vectors-<environment>-<account-id>" in template
    assert "novamind-aiagent-rag-<environment>" in template
    assert "EmbeddingCompatibilityRequired" in template
    assert "S3VectorsLimitations" in template
    assert "AMAZON_BEDROCK_TEXT, AMAZON_BEDROCK_METADATA" in template
    assert "tenant_id, owner_id, document_id, document_status=authorized" in template
    assert "exact-match filtering only" in template
    assert "DeploymentBlocker" in template
    assert re.search(r"(?m)^\s*Dimension\s*:", template) is None
    assert re.search(r"(?m)^\s*DistanceMetric\s*:", template) is None


def test_knowledge_base_design_preserves_bedrock_only_and_embedding_review_gate() -> None:
    template = _template("phase4b3-knowledgebase-nondeployable.yaml")

    assert "AWS::Bedrock::KnowledgeBase" in template
    assert "AWS::Bedrock::DataSource" in template
    assert "AWS::IAM::Role" in template
    assert "Service: bedrock.amazonaws.com" in template
    assert "aws:SourceAccount: !Ref AWSAccountId" in template
    assert "knowledge-base/*" in template
    assert "TrustPolicyReview" in template
    assert 'KnowledgeBaseType: "VECTOR"' in template
    assert 'EmbeddingModelDecision: "UNRESOLVED' in template
    for field in ("tenant_id", "owner_id", "document_id", "authorized document status"):
        assert field in template
    assert "bedrock:InvokeModel" not in template
    assert 'Resource: "*"' not in template


def test_knowledge_base_design_documents_metadata_and_cross_tenant_rejection() -> None:
    design = (POLICY_DIR / "PHASE4B3_KNOWLEDGE_BASE_DESIGN.md").read_text(encoding="utf-8")

    for required in (
        "tenant_id",
        "owner_id",
        "document_id",
        "authorized document status",
        "exact-match",
        "cross-tenant",
        "response-side",
        "metadata sidecar",
        "per-vector metadata",
        "Revoked membership",
        "Ingestion and deletion",
        "metadataAttributes",
        "10 KB",
        "1 KB",
        "35-key",
        "Browser users never receive",
        "fresh\ntrusted membership",
    ):
        assert required in design


def test_phase4b3_design_has_no_aws_execution_mechanism() -> None:
    for name in TEMPLATES:
        template = _template(name).lower()
        assert "aws cloudformation deploy" not in template
        assert "aws s3vectors" not in template
        assert "aws bedrock-agent" not in template
