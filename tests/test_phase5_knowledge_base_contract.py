"""Offline security contracts for the Phase 5 Bedrock Knowledge Base stack."""

from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = (
    PROJECT_ROOT / "infra" / "cloudformation" / "phase5" / "ai-agent-novamind-knowledge-base-dev.yaml"
)
SAMPLE_METADATA_PATH = PROJECT_ROOT / "examples" / "phase5" / "authorized-sample.txt.metadata.json"


def _template() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def test_knowledge_base_stack_is_approval_gated_and_has_only_six_resources() -> None:
    template = _template()
    resources = template.split("Resources:\n", 1)[1].split("\nOutputs:", 1)[0]

    assert "KNOWLEDGE-BASE-APPROVED" in template
    assert "IsApproved: !Equals [!Ref DeploymentApproval, KNOWLEDGE-BASE-APPROVED]" in template
    assert resources.count("    Condition: IsApproved") == 6
    for resource in (
        "AWS::S3Vectors::VectorBucket",
        "AWS::S3Vectors::VectorBucketPolicy",
        "AWS::S3Vectors::Index",
        "AWS::Bedrock::KnowledgeBase",
        "AWS::Bedrock::DataSource",
        "AWS::IAM::Role",
    ):
        assert resource in resources
    for prohibited in ("AWS::OpenSearchServerless", "AWS::EC2::", "AWS::RDS::", "AWS::ECS::"):
        assert prohibited not in template


def test_knowledge_base_uses_reviewed_titan_s3_vectors_and_metadata_contract() -> None:
    template = _template()

    for required in (
        "StorageConfiguration:",
        "Type: S3_VECTORS",
        "amazon.titan-embed-text-v2:0",
        "Dimension: 1024",
        "EmbeddingDataType: FLOAT32",
        "DataType: float32",
        "DistanceMetric: cosine",
        "AMAZON_BEDROCK_TEXT",
        "AMAZON_BEDROCK_METADATA",
        "DataDeletionPolicy: RETAIN",
    ):
        assert required in template
    non_filterable = template.split("NonFilterableMetadataKeys:", 1)[1].split("Tags:", 1)[0]
    for filterable in ("tenant_id", "owner_id", "document_id", "document_status"):
        assert filterable not in non_filterable


def test_knowledge_base_role_is_scoped_to_approved_model_source_and_index() -> None:
    template = _template()

    for required in (
        "Service: bedrock.amazonaws.com",
        "aws:SourceAccount",
        "knowledge-base/*",
        "s3:GetObject",
        "s3:ListBucket",
        "s3:prefix",
        "bedrock:InvokeModel",
        "s3vectors:PutVectors",
        "s3vectors:DeleteVectors",
        "s3vectors:QueryVectors",
        "!GetAtt VectorIndex.IndexArn",
    ):
        assert required in template
    assert 'Action: "*"' not in template
    assert 'Resource: "*"' not in template


def test_offline_sample_uses_only_server_controlled_authorized_metadata() -> None:
    metadata = json.loads(SAMPLE_METADATA_PATH.read_text(encoding="utf-8"))

    assert metadata == {
        "metadataAttributes": {
            "tenant_id": "demo-tenant",
            "owner_id": "demo-owner",
            "document_id": "demo-document-0001",
            "document_status": "authorized",
        }
    }
