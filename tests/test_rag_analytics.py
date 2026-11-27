"""Focused contracts for fail-open private-RAG aggregate telemetry."""

from pathlib import Path
from types import SimpleNamespace

from admin_monitoring import CloudWatchAdminMonitoringService
from rag.service import CloudWatchRagTelemetry

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class RecordingCloudWatch:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def put_metric_data(self, **kwargs: object) -> None:
        self.calls.append(kwargs)


class FailingCloudWatch:
    def put_metric_data(self, **kwargs: object) -> None:
        raise RuntimeError("telemetry unavailable")


class EmptyMetricCloudWatch:
    def get_metric_data(self, **kwargs: object) -> dict[str, object]:
        return {"MetricDataResults": []}


def _metrics(call: dict[str, object]) -> dict[str, float]:
    metric_data = call["MetricData"]
    assert isinstance(metric_data, list)
    return {
        str(datum["MetricName"]): float(datum["Value"])
        for datum in metric_data
        if isinstance(datum, dict)
    }


def test_private_rag_telemetry_emits_only_fixed_numeric_aggregates() -> None:
    cloudwatch = RecordingCloudWatch()
    telemetry = CloudWatchRagTelemetry(cloudwatch)

    telemetry.record_retrieval(successful=True, latency_ms=12.5, authorized_chunk_count=0)
    telemetry.record_research_result(citation_count=2, insufficient_evidence=False)

    assert len(cloudwatch.calls) == 2
    for call in cloudwatch.calls:
        assert call["Namespace"] == "NovaMindAI/Research"
        for datum in call["MetricData"]:
            assert datum["Dimensions"] == [{"Name": "Service", "Value": "PrivateRAG"}]
    assert _metrics(cloudwatch.calls[0]) == {
        "RetrievalRequests": 1.0,
        "RetrievalSuccesses": 1.0,
        "RetrievalFailures": 0.0,
        "RetrievalLatencyMilliseconds": 12.5,
        "AuthorizedChunks": 0.0,
    }
    assert _metrics(cloudwatch.calls[1]) == {
        "GeneratedCitations": 2.0,
        "InsufficientEvidenceOutcomes": 0.0,
    }


def test_private_rag_telemetry_failure_is_fail_open() -> None:
    telemetry = CloudWatchRagTelemetry(FailingCloudWatch())

    telemetry.record_retrieval(successful=False, latency_ms=3, authorized_chunk_count=0)
    telemetry.record_research_result(citation_count=0, insufficient_evidence=True)


def test_rag_metrics_remain_unavailable_when_measurements_are_missing() -> None:
    settings = SimpleNamespace(
        agentcore_enabled=False,
        agentcore_runtime_arn="",
        bedrock_model_id="us.amazon.nova-2-lite-v1:0",
        membership_table_name="ai-agent-novamind-memberships-dev",
        document_lifecycle_table_name="ai-agent-novamind-documents-dev",
    )
    service = CloudWatchAdminMonitoringService(
        settings=settings,
        dynamodb=object(),
        knowledge_base=object(),
        cloudwatch=EmptyMetricCloudWatch(),
    )

    rag = service.observability_metrics("1h")["rag"]

    assert rag["available"] is False
    assert rag["complete"] is False
    assert all(metric["available"] is False for metric in rag["metrics"].values())


def test_rag_dashboard_contract_uses_measured_aggregate_metrics_only() -> None:
    monitoring = (PROJECT_ROOT / "admin_monitoring.py").read_text(encoding="utf-8")
    agentic = (PROJECT_ROOT / "rag" / "agentic.py").read_text(encoding="utf-8")
    frontend = (PROJECT_ROOT / "frontend" / "admin.js").read_text(encoding="utf-8")
    markup = (PROJECT_ROOT / "frontend" / "admin.html").read_text(encoding="utf-8")
    agentcore_template = (
        PROJECT_ROOT
        / "infra"
        / "cloudformation"
        / "phase-agentcore"
        / "ai-agent-novamind-agentcore-dev.yaml"
    ).read_text(encoding="utf-8")

    for metric in (
        "RetrievalRequests",
        "RetrievalSuccesses",
        "RetrievalFailures",
        "RetrievalLatencyMilliseconds",
        "AuthorizedChunks",
        "GeneratedCitations",
        "InsufficientEvidenceOutcomes",
    ):
        assert metric in monitoring
    assert '"Service", "Value": "PrivateRAG"' in monitoring
    assert "def _finalize_result" in agentic
    assert "record_research_result" in agentic
    assert "PublishPrivateRagMetrics" in agentcore_template
    assert "cloudwatch:namespace: NovaMindAI/Research" in agentcore_template
    assert 'services.rag' in frontend
    assert '"ragMetricsChart"' in frontend
    assert 'id="ragMetrics"' in markup
    assert 'id="ragMetricsChart"' in markup
