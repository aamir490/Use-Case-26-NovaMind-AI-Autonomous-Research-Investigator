"""Offline contracts for server-authoritative Admin monitoring."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from admin_monitoring import CloudWatchAdminMonitoringService
from config import Settings


class FakeDynamoDb:
    def __init__(self, *, fail_table: str | None = None, table_status: str = "ACTIVE") -> None:
        self.fail_table = fail_table
        self.table_status = table_status
        self.tables: list[str] = []

    def describe_table(self, *, TableName: str) -> dict[str, Any]:
        self.tables.append(TableName)
        if TableName == self.fail_table:
            raise RuntimeError("provider details must not be returned")
        return {"Table": {"TableStatus": self.table_status}}


class FakeKnowledgeBase:
    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.ids: list[str] = []

    def get_knowledge_base(self, *, knowledgeBaseId: str) -> dict[str, Any]:
        self.ids.append(knowledgeBaseId)
        if self.fails:
            raise RuntimeError("provider details must not be returned")
        return {"knowledgeBase": {"status": "ACTIVE"}}


class FakeAgentCore:
    def get_agent_runtime(self, *, agentRuntimeId: str) -> dict[str, Any]:
        assert agentRuntimeId == "runtime-123"
        return {"status": "READY"}


class FakeCloudWatch:
    def __init__(self, *pages: dict[str, Any]) -> None:
        self.pages = list(pages) or [{"MetricDataResults": []}]
        self.metric_queries: list[dict[str, Any]] = []
        self.published: list[dict[str, Any]] = []

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        self.metric_queries.append(kwargs)
        index = len(self.metric_queries) - 1
        if index >= len(self.pages):
            raise AssertionError("Unexpected CloudWatch pagination request")
        return self.pages[index]

    def put_metric_data(self, **kwargs: Any) -> None:
        self.published.append(kwargs)


def _settings(**overrides: Any) -> Settings:
    values = {
        "membership_table_name": "ai-agent-novamind-memberships-dev",
        "document_lifecycle_table_name": "ai-agent-novamind-documents-dev",
        "knowledge_base_id": "SE64L30KB3",
    }
    values.update(overrides)
    return Settings(**values)


def _service(
    *,
    cloudwatch: FakeCloudWatch | None = None,
    dynamodb: FakeDynamoDb | None = None,
    knowledge_base: FakeKnowledgeBase | None = None,
) -> CloudWatchAdminMonitoringService:
    return CloudWatchAdminMonitoringService(
        settings=_settings(),
        dynamodb=dynamodb or FakeDynamoDb(),
        knowledge_base=knowledge_base or FakeKnowledgeBase(),
        cloudwatch=cloudwatch or FakeCloudWatch(),
        now=lambda: datetime(2026, 11, 25, 12, tzinfo=UTC),
    )


def _metric_page(
    *,
    requests: list[float],
    successes: list[float],
    failures: list[float],
    latency_sum: list[float],
    latency_samples: list[float],
    next_token: str | None = None,
    status_code: str = "Complete",
) -> dict[str, Any]:
    page = {
        "MetricDataResults": [
            {"Id": "requests", "Values": requests, "StatusCode": status_code},
            {"Id": "successes", "Values": successes, "StatusCode": status_code},
            {"Id": "failures", "Values": failures, "StatusCode": status_code},
            {"Id": "latency_sum", "Values": latency_sum, "StatusCode": status_code},
            {"Id": "latency_samples", "Values": latency_samples, "StatusCode": status_code},
        ]
    }
    if next_token is not None:
        page["NextToken"] = next_token
    return page


def test_status_reports_only_scoped_dependency_observations() -> None:
    dynamodb = FakeDynamoDb()
    knowledge_base = FakeKnowledgeBase()

    response = _service(dynamodb=dynamodb, knowledge_base=knowledge_base).status()

    assert response == {
        "application": {"status": "healthy"},
        "dependencies": [
            {"name": "membership_table", "status": "healthy"},
            {"name": "document_lifecycle_table", "status": "healthy"},
            {"name": "knowledge_base", "status": "healthy"},
            {"name": "agentcore_runtime", "status": "disabled"},
        ],
    }
    assert dynamodb.tables == [
        "ai-agent-novamind-memberships-dev",
        "ai-agent-novamind-documents-dev",
    ]
    assert knowledge_base.ids == ["SE64L30KB3"]
    assert "tenant" not in str(response).lower()
    assert "owner" not in str(response).lower()


def test_status_hides_dependency_provider_failures() -> None:
    response = _service(knowledge_base=FakeKnowledgeBase(fails=True)).status()

    assert {"name": "knowledge_base", "status": "unavailable"} in response["dependencies"]
    assert "provider details" not in str(response)


def test_transitional_dependencies_are_unavailable_not_healthy() -> None:
    response = _service(dynamodb=FakeDynamoDb(table_status="CREATING")).status()

    assert {"name": "membership_table", "status": "unavailable"} in response["dependencies"]
    assert {"name": "document_lifecycle_table", "status": "unavailable"} in response["dependencies"]


def test_agentcore_health_uses_the_top_level_runtime_status() -> None:
    response = CloudWatchAdminMonitoringService(
        settings=_settings(
            agentcore_enabled=True,
            agentcore_runtime_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/runtime-123",
        ),
        dynamodb=FakeDynamoDb(),
        knowledge_base=FakeKnowledgeBase(),
        cloudwatch=FakeCloudWatch(),
        agentcore=FakeAgentCore(),
        now=lambda: datetime(2026, 11, 25, 12, tzinfo=UTC),
    ).status()

    assert {"name": "agentcore_runtime", "status": "healthy"} in response["dependencies"]


def test_metrics_are_available_only_when_all_measured_values_exist() -> None:
    cloudwatch = FakeCloudWatch(
        _metric_page(
            requests=[4.0],
            successes=[3.0],
            failures=[1.0],
            latency_sum=[509.0],
            latency_samples=[4.0],
        )
    )

    response = _service(cloudwatch=cloudwatch).research_metrics()

    assert response == {
        "available": True,
        "window_minutes": 60,
        "request_count": 4,
        "success_count": 3,
        "failure_count": 1,
        "average_latency_ms": 127.25,
    }
    query = cloudwatch.metric_queries[0]
    assert query["StartTime"] == datetime(2026, 11, 25, 11, tzinfo=UTC)
    assert query["EndTime"] == datetime(2026, 11, 25, 12, tzinfo=UTC)
    assert {item["Id"] for item in query["MetricDataQueries"]} == {
        "requests",
        "successes",
        "failures",
        "latency_sum",
        "latency_samples",
    }
    assert all(
        item["MetricStat"]["Metric"]["Namespace"] == "NovaMindAI/Research"
        for item in query["MetricDataQueries"]
    )


def test_missing_metrics_are_unavailable_not_fabricated() -> None:
    cloudwatch = FakeCloudWatch(
        _metric_page(
            requests=[],
            successes=[1.0],
            failures=[0.0],
            latency_sum=[10.0],
            latency_samples=[1.0],
        )
    )

    assert _service(cloudwatch=cloudwatch).research_metrics() == {"available": False}


def test_success_only_legacy_metrics_infer_zero_failures() -> None:
    response = _service(
        cloudwatch=FakeCloudWatch(
            _metric_page(
                requests=[3.0],
                successes=[3.0],
                failures=[],
                latency_sum=[300.0],
                latency_samples=[3.0],
            )
        )
    ).research_metrics()

    assert response["success_count"] == 3
    assert response["failure_count"] == 0
    assert response["average_latency_ms"] == 100.0


def test_failure_only_legacy_metrics_infer_zero_successes() -> None:
    response = _service(
        cloudwatch=FakeCloudWatch(
            _metric_page(
                requests=[2.0],
                successes=[],
                failures=[2.0],
                latency_sum=[320.0],
                latency_samples=[2.0],
            )
        )
    ).research_metrics()

    assert response["success_count"] == 0
    assert response["failure_count"] == 2
    assert response["average_latency_ms"] == 160.0


def test_mixed_metrics_aggregate_all_datapoints_in_the_window() -> None:
    response = _service(
        cloudwatch=FakeCloudWatch(
            _metric_page(
                requests=[2.0, 3.0],
                successes=[1.0, 2.0],
                failures=[1.0, 1.0],
                latency_sum=[180.0, 420.0],
                latency_samples=[2.0, 3.0],
            )
        )
    ).research_metrics()

    assert response == {
        "available": True,
        "window_minutes": 60,
        "request_count": 5,
        "success_count": 3,
        "failure_count": 2,
        "average_latency_ms": 120.0,
    }


def test_partial_or_incomplete_cloudwatch_results_are_unavailable() -> None:
    partial = _service(
        cloudwatch=FakeCloudWatch(
            _metric_page(
                requests=[1.0],
                successes=[1.0],
                failures=[0.0],
                latency_sum=[90.0],
                latency_samples=[1.0],
                status_code="PartialData",
            )
        )
    ).research_metrics()
    incomplete_pages = _service(
        cloudwatch=FakeCloudWatch(
            _metric_page(
                requests=[1.0],
                successes=[1.0],
                failures=[0.0],
                latency_sum=[90.0],
                latency_samples=[1.0],
                next_token="next",
            ),
            _metric_page(
                requests=[1.0],
                successes=[1.0],
                failures=[0.0],
                latency_sum=[90.0],
                latency_samples=[1.0],
                next_token="next",
            ),
        )
    ).research_metrics()

    assert partial == {"available": False}
    assert incomplete_pages == {"available": False}


def test_hour_boundary_pages_use_weighted_latency_aggregation() -> None:
    cloudwatch = FakeCloudWatch(
        _metric_page(
            requests=[2.0],
            successes=[2.0],
            failures=[0.0],
            latency_sum=[200.0],
            latency_samples=[2.0],
            next_token="next",
        ),
        _metric_page(
            requests=[3.0],
            successes=[1.0],
            failures=[2.0],
            latency_sum=[600.0],
            latency_samples=[3.0],
        ),
    )

    response = _service(cloudwatch=cloudwatch).research_metrics()

    assert response == {
        "available": True,
        "window_minutes": 60,
        "request_count": 5,
        "success_count": 3,
        "failure_count": 2,
        "average_latency_ms": 160.0,
    }
    assert cloudwatch.metric_queries[1]["NextToken"] == "next"


def test_research_metric_emission_excludes_question_and_identity_content() -> None:
    cloudwatch = FakeCloudWatch()

    _service(cloudwatch=cloudwatch).record_research(successful=False, latency_ms=83)

    published = cloudwatch.published[0]
    assert published["Namespace"] == "NovaMindAI/Research"
    assert {datum["MetricName"] for datum in published["MetricData"]} == {
        "ResearchRequests",
        "ResearchSuccesses",
        "ResearchFailures",
        "ResearchLatencyMilliseconds",
    }
    assert {
        datum["MetricName"]: datum["Value"]
        for datum in published["MetricData"]
        if datum["MetricName"] in {"ResearchSuccesses", "ResearchFailures"}
    } == {"ResearchSuccesses": 0, "ResearchFailures": 1}
    _service(cloudwatch=cloudwatch).record_research(successful=True, latency_ms=71)
    success_outcomes = {
        datum["MetricName"]: datum["Value"]
        for datum in cloudwatch.published[1]["MetricData"]
        if datum["MetricName"] in {"ResearchSuccesses", "ResearchFailures"}
    }
    assert success_outcomes == {"ResearchSuccesses": 1, "ResearchFailures": 0}
    assert "question" not in str(published).lower()
    assert "tenant" not in str(published).lower()
    assert "owner" not in str(published).lower()
