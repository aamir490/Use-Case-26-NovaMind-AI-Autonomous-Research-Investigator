"""Focused offline contracts for Phase 2 Admin observability."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from admin_monitoring import CloudWatchAdminMonitoringService
from config import Settings


class _Dynamo:
    def describe_table(self, *, TableName: str) -> dict[str, Any]:
        return {"Table": {"TableStatus": "ACTIVE"}}


class _KnowledgeBase:
    def get_knowledge_base(self, *, knowledgeBaseId: str) -> dict[str, Any]:
        return {"knowledgeBase": {"status": "ACTIVE"}}


class _CloudWatch:
    def __init__(self, timestamp: datetime) -> None:
        self.timestamp = timestamp
        self.calls: list[dict[str, Any]] = []

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        results = []
        for query in kwargs["MetricDataQueries"]:
            identifier = query["Id"]
            value = 1.0
            if identifier.endswith("failures"):
                value = 0.0
            results.append(
                {
                    "Id": identifier,
                    "StatusCode": "Complete",
                    "Values": [value],
                    "Timestamps": [self.timestamp],
                }
            )
        return {"MetricDataResults": results}

    def put_metric_data(self, **kwargs: Any) -> None:
        del kwargs


def test_observability_uses_fixed_configured_metrics_and_time_window(monkeypatch: Any) -> None:
    now = datetime(2026, 11, 25, 12, tzinfo=UTC)
    cloudwatch = _CloudWatch(now)
    monkeypatch.setenv("NOVAMIND_MONITORING_API_ID", "configured-api-id")
    monkeypatch.setenv("NOVAMIND_MONITORING_LAMBDA_FUNCTION_NAME", "ai-agent-novamind-application-dev")
    monkeypatch.setenv(
        "NOVAMIND_MONITORING_AGENTCORE_METRIC_NAME",
        "ai_agent_novamind_agentcore_dev::DEFAULT",
    )
    service = CloudWatchAdminMonitoringService(
        settings=Settings(
            membership_table_name="ai-agent-novamind-memberships-dev",
            document_lifecycle_table_name="ai-agent-novamind-documents-dev",
            knowledge_base_id="SE64L30KB3",
            bedrock_model_id="us.amazon.nova-2-lite-v1:0",
            agentcore_enabled=True,
            agentcore_runtime_arn=(
                "arn:aws:bedrock-agentcore:us-east-1:123456789012:"
                "runtime/ai_agent_novamind_agentcore_dev-1234567890"
            ),
        ),
        dynamodb=_Dynamo(),
        knowledge_base=_KnowledgeBase(),
        cloudwatch=cloudwatch,
        now=lambda: now,
    )

    response = service.observability_metrics("6h")

    assert response["window"] == "6h"
    assert response["window_minutes"] == 360
    assert response["services"]["bedrock"]["scope"] == "model_level"
    assert response["services"]["agentcore"]["available"] is True
    assert len(cloudwatch.calls) == 1
    query = cloudwatch.calls[0]
    assert query["StartTime"] == datetime(2026, 11, 25, 6, tzinfo=UTC)
    assert query["EndTime"] == now
    assert all(item["MetricStat"]["Period"] == 300 for item in query["MetricDataQueries"])
    assert all(item["MetricStat"]["Metric"]["Namespace"] != "*" for item in query["MetricDataQueries"])
    assert {item["MetricStat"]["Metric"]["Namespace"] for item in query["MetricDataQueries"]} >= {
        "AWS/ApiGateway",
        "AWS/Bedrock",
        "AWS/Bedrock-AgentCore",
        "AWS/DynamoDB",
        "AWS/Lambda",
        "NovaMindAI/Research",
    }


def test_observability_rejects_unbounded_client_windows() -> None:
    service = CloudWatchAdminMonitoringService(
        settings=Settings(),
        dynamodb=_Dynamo(),
        knowledge_base=_KnowledgeBase(),
        cloudwatch=_CloudWatch(datetime(2026, 11, 25, 12, tzinfo=UTC)),
    )

    response = service.observability_metrics("999h")

    assert response == {
        "available": False,
        "window": "999h",
        "services": {},
        "research": {"available": False},
        "rag": {"available": False, "detail": "Not configured."},
    }
