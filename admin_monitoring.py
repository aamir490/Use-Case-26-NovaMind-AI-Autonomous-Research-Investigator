"""Server-authoritative, read-only monitoring for the Admin Dashboard."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any, Protocol

from config import Settings
from logging_config import logger

_METRIC_NAMESPACE = "NovaMindAI/Research"
_METRIC_DIMENSIONS = [{"Name": "Service", "Value": "PrivateResearch"}]
_RAG_METRIC_DIMENSIONS = [{"Name": "Service", "Value": "PrivateRAG"}]
_MAX_METRIC_PAGES = 8
_WINDOWS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}
_PERIODS = {"1h": 60, "6h": 300, "24h": 300}


class MonitoringClient(Protocol):
    """Only the scoped DynamoDB health operation is needed by monitoring."""

    def describe_table(self, *, TableName: str) -> Mapping[str, Any]: ...


class KnowledgeBaseClient(Protocol):
    """Only the scoped Bedrock Knowledge Base health operation is needed."""

    def get_knowledge_base(self, *, knowledgeBaseId: str) -> Mapping[str, Any]: ...


class AgentCoreControlClient(Protocol):
    """Only the scoped AgentCore runtime health operation is needed."""

    def get_agent_runtime(self, *, agentRuntimeId: str) -> Mapping[str, Any]: ...


class CloudWatchMetricsClient(Protocol):
    """CloudWatch operations permitted to the server-side dashboard service."""

    def get_metric_data(self, **kwargs: Any) -> Mapping[str, Any]: ...

    def put_metric_data(self, **kwargs: Any) -> Any: ...


class CloudWatchAdminMonitoringService:
    """Produce redacted, fixed-scope monitoring responses for authorized Admins."""

    def __init__(
        self,
        *,
        settings: Settings,
        dynamodb: MonitoringClient,
        knowledge_base: KnowledgeBaseClient,
        cloudwatch: CloudWatchMetricsClient,
        agentcore: AgentCoreControlClient | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._dynamodb = dynamodb
        self._knowledge_base = knowledge_base
        self._cloudwatch = cloudwatch
        self._agentcore = agentcore
        self._now = now or (lambda: datetime.now(UTC))

    def status(self) -> dict[str, Any]:
        """Return only dependency state, never provider details or tenant data."""

        dependencies = [
            self._probe_status(
                "membership_table",
                lambda: self._dynamodb.describe_table(TableName=self._settings.membership_table_name),
                path=("Table", "TableStatus"),
                expected={"ACTIVE"},
            ),
            self._probe_status(
                "document_lifecycle_table",
                lambda: self._dynamodb.describe_table(TableName=self._settings.document_lifecycle_table_name),
                path=("Table", "TableStatus"),
                expected={"ACTIVE"},
            ),
            self._probe_status(
                "knowledge_base",
                lambda: self._knowledge_base.get_knowledge_base(
                    knowledgeBaseId=self._settings.knowledge_base_id
                ),
                path=("knowledgeBase", "status"),
                expected={"ACTIVE"},
            ),
            self._agentcore_status(),
        ]
        return {"application": {"status": "healthy"}, "dependencies": dependencies}

    def research_metrics(self, window: str = "1h") -> dict[str, Any]:
        """Return the stable Phase 1 research-metrics response contract."""

        window_data = self._window(window)
        if window_data is None:
            return {"available": False}
        start, end, period = window_data
        pages = self._get_metric_pages(queries=self._research_metric_queries(period), start=start, end=end)
        if pages is None:
            return {"available": False}

        values = {
            metric_id: self._metric_values(pages, metric_id)
            for metric_id in (
                "requests",
                "successes",
                "failures",
                "latency_sum",
                "latency_samples",
            )
        }
        if any(metric_values is None for metric_values in values.values()):
            return {"available": False}

        requests = self._whole_count(values["requests"])
        successes = self._whole_count(values["successes"])
        failures = self._whole_count(values["failures"])
        latency_sum = self._finite_total(values["latency_sum"])
        latency_samples = self._finite_total(values["latency_samples"])
        completed_outcomes = self._complete_outcome_counts(
            requests=requests, successes=successes, failures=failures
        )
        if (
            completed_outcomes is None
            or latency_sum is None
            or latency_samples is None
            or latency_samples <= 0
            or requests is None
            or requests <= 0
            or latency_samples != requests
        ):
            return {"available": False}

        success_count, failure_count = completed_outcomes
        return {
            "available": True,
            "window_minutes": int((end - start).total_seconds() / 60),
            "request_count": requests,
            "success_count": success_count,
            "failure_count": failure_count,
            "average_latency_ms": round(latency_sum / latency_samples, 2),
        }

    def observability_metrics(self, window: str = "1h") -> dict[str, Any]:
        """Return fixed-scope historical measurements for the Admin dashboard.

        The caller chooses only one of three bounded time windows. Namespaces,
        resource identifiers, dimensions, and statistics remain server-owned.
        """

        window_data = self._window(window)
        if window_data is None:
            return self._observability_unavailable(window)

        start, end, period = window_data
        specifications = self._observability_specifications(period)
        pages = self._get_metric_pages(
            queries=[specification["query"] for specification in specifications],
            start=start,
            end=end,
        )
        if pages is None:
            return self._observability_unavailable(window)

        services: dict[str, dict[str, Any]] = {}
        for specification in specifications:
            service = specification["service"]
            service_payload = services.setdefault(
                service,
                {"available": False, "complete": False, "metrics": {}},
            )
            measurement = self._measurement(
                pages,
                specification["identifier"],
                unit=specification["unit"],
                aggregation=specification["aggregation"],
            )
            service_payload["metrics"][specification["key"]] = measurement

        self._finalise_services(services)
        self._add_service_metadata(services)
        research = self._research_summary_from_service(services.get("research", {}), window)
        return {
            "available": any(bool(service.get("available")) for service in services.values()),
            "window": window,
            "window_minutes": int((end - start).total_seconds() / 60),
            "generated_at": self._timestamp(end),
            "services": services,
            "research": research,
            "rag": services.get(
                "rag",
                {
                    "available": False,
                    "complete": False,
                    "metrics": {},
                    "detail": "Safe aggregate retrieval telemetry is unavailable.",
                },
            ),
        }

    def record_research(self, *, successful: bool, latency_ms: float) -> None:
        """Emit outcome-complete aggregate telemetry without request content."""

        if not isinstance(latency_ms, (int, float)) or not isfinite(latency_ms) or latency_ms < 0:
            return
        try:
            self._cloudwatch.put_metric_data(
                Namespace=_METRIC_NAMESPACE,
                MetricData=[
                    self._metric_datum("ResearchRequests", 1, "Count"),
                    self._metric_datum("ResearchSuccesses", 1 if successful else 0, "Count"),
                    self._metric_datum("ResearchFailures", 0 if successful else 1, "Count"),
                    self._metric_datum("ResearchLatencyMilliseconds", float(latency_ms), "Milliseconds"),
                ],
            )
        except Exception:
            logger.warning(
                "Admin monitoring telemetry publish failed",
                extra={
                    "event": "monitoring_publish_failed",
                    "component": "admin_monitoring",
                },
            )

    def _agentcore_status(self) -> dict[str, str]:
        if not self._settings.agentcore_enabled:
            return {"name": "agentcore_runtime", "status": "disabled"}
        if self._agentcore is None or not self._settings.agentcore_runtime_arn:
            return {"name": "agentcore_runtime", "status": "unavailable"}
        runtime_id = self._settings.agentcore_runtime_arn.rsplit("/", 1)[-1]
        return self._probe_status(
            "agentcore_runtime",
            lambda: self._agentcore.get_agent_runtime(agentRuntimeId=runtime_id),
            path=("status",),
            expected={"READY"},
        )

    def _probe_status(
        self,
        name: str,
        operation: Callable[[], Mapping[str, Any]],
        *,
        path: tuple[str, ...],
        expected: set[str],
    ) -> dict[str, str]:
        try:
            payload: Any = operation()
            for segment in path:
                if not isinstance(payload, Mapping):
                    return {"name": name, "status": "unavailable"}
                payload = payload.get(segment)
            if isinstance(payload, str) and payload in expected:
                return {"name": name, "status": "healthy"}
        except Exception:
            logger.warning(
                "Admin dependency probe failed",
                extra={"event": "monitoring_probe_failed", "component": name},
            )
        return {"name": name, "status": "unavailable"}

    def _window(self, window: str) -> tuple[datetime, datetime, int] | None:
        duration = _WINDOWS.get(window)
        if duration is None:
            return None
        end = self._now().astimezone(UTC)
        return end - duration, end, _PERIODS[window]

    def _research_metric_queries(self, period: int) -> list[dict[str, Any]]:
        return [
            self._query(
                "requests",
                _METRIC_NAMESPACE,
                "ResearchRequests",
                _METRIC_DIMENSIONS,
                period,
                "Sum",
            ),
            self._query(
                "successes",
                _METRIC_NAMESPACE,
                "ResearchSuccesses",
                _METRIC_DIMENSIONS,
                period,
                "Sum",
            ),
            self._query(
                "failures",
                _METRIC_NAMESPACE,
                "ResearchFailures",
                _METRIC_DIMENSIONS,
                period,
                "Sum",
            ),
            self._query(
                "latency_sum",
                _METRIC_NAMESPACE,
                "ResearchLatencyMilliseconds",
                _METRIC_DIMENSIONS,
                period,
                "Sum",
            ),
            self._query(
                "latency_samples",
                _METRIC_NAMESPACE,
                "ResearchLatencyMilliseconds",
                _METRIC_DIMENSIONS,
                period,
                "SampleCount",
            ),
        ]

    def _observability_specifications(self, period: int) -> list[dict[str, Any]]:
        specifications: list[dict[str, Any]] = []

        def add(
            service: str,
            key: str,
            namespace: str,
            metric_name: str,
            dimensions: Sequence[Mapping[str, str]],
            statistic: str,
            unit: str,
            aggregation: str,
        ) -> None:
            identifier = f"{service}_{key}".replace("-", "_")
            specifications.append(
                {
                    "service": service,
                    "key": key,
                    "identifier": identifier,
                    "unit": unit,
                    "aggregation": aggregation,
                    "query": self._query(identifier, namespace, metric_name, dimensions, period, statistic),
                }
            )

        def add_average(
            service: str,
            key: str,
            namespace: str,
            metric_name: str,
            dimensions: Sequence[Mapping[str, str]],
            unit: str,
        ) -> None:
            add(
                service,
                f"{key}_sum",
                namespace,
                metric_name,
                dimensions,
                "Sum",
                unit,
                "sum",
            )
            add(
                service,
                f"{key}_samples",
                namespace,
                metric_name,
                dimensions,
                "SampleCount",
                "Count",
                "sum",
            )

        for key, metric in (
            ("retrieval_requests", "RetrievalRequests"),
            ("retrieval_successes", "RetrievalSuccesses"),
            ("retrieval_failures", "RetrievalFailures"),
            ("authorized_chunks", "AuthorizedChunks"),
            ("generated_citations", "GeneratedCitations"),
            ("insufficient_evidence_outcomes", "InsufficientEvidenceOutcomes"),
        ):
            add(
                "rag",
                key,
                _METRIC_NAMESPACE,
                metric,
                _RAG_METRIC_DIMENSIONS,
                "Sum",
                "Count",
                "sum",
            )
        add_average(
            "rag",
            "retrieval_latency_ms",
            _METRIC_NAMESPACE,
            "RetrievalLatencyMilliseconds",
            _RAG_METRIC_DIMENSIONS,
            "Milliseconds",
        )

        agentcore_dimensions = self._agentcore_dimensions()
        if agentcore_dimensions is not None:
            for key, metric in (
                ("invocations", "Invocations"),
                ("sessions", "Sessions"),
                ("errors", "Errors"),
                ("user_errors", "UserErrors"),
                ("system_errors", "SystemErrors"),
                ("throttles", "Throttles"),
            ):
                add(
                    "agentcore",
                    key,
                    "AWS/Bedrock-AgentCore",
                    metric,
                    agentcore_dimensions,
                    "Sum",
                    "Count",
                    "sum",
                )
            for key, metric in (("latency_ms", "Latency"), ("duration_ms", "Duration")):
                add_average(
                    "agentcore",
                    key,
                    "AWS/Bedrock-AgentCore",
                    metric,
                    agentcore_dimensions,
                    "Milliseconds",
                )
            usage_dimensions = [
                {"Name": "Resource", "Value": self._settings.agentcore_runtime_arn},
                {"Name": "Service", "Value": "AgentCore.Runtime"},
            ]
            add(
                "agentcore",
                "cpu_vcpu_hours",
                "AWS/Bedrock-AgentCore",
                "CPUUsed-vCPUHours",
                usage_dimensions,
                "Sum",
                "vCPU-Hours",
                "sum",
            )
            add(
                "agentcore",
                "memory_gb_hours",
                "AWS/Bedrock-AgentCore",
                "MemoryUsed-GBHours",
                usage_dimensions,
                "Sum",
                "GB-Hours",
                "sum",
            )

        bedrock_dimensions = [{"Name": "ModelId", "Value": self._settings.bedrock_model_id}]
        for key, metric in (
            ("invocations", "Invocations"),
            ("input_tokens", "InputTokenCount"),
            ("output_tokens", "OutputTokenCount"),
        ):
            add(
                "bedrock",
                key,
                "AWS/Bedrock",
                metric,
                bedrock_dimensions,
                "Sum",
                "Count",
                "sum",
            )
        for key, metric in (
            ("invocation_latency_ms", "InvocationLatency"),
            ("time_to_first_token_ms", "TimeToFirstToken"),
        ):
            add_average(
                "bedrock",
                key,
                "AWS/Bedrock",
                metric,
                bedrock_dimensions,
                "Milliseconds",
            )
        add(
            "bedrock",
            "estimated_tpm_quota_usage",
            "AWS/Bedrock",
            "EstimatedTPMQuotaUsage",
            bedrock_dimensions,
            "Maximum",
            "Count",
            "maximum",
        )

        lambda_name = os.getenv("NOVAMIND_MONITORING_LAMBDA_FUNCTION_NAME", "")
        if lambda_name:
            lambda_dimensions = [{"Name": "FunctionName", "Value": lambda_name}]
            for key, metric in (
                ("invocations", "Invocations"),
                ("errors", "Errors"),
                ("throttles", "Throttles"),
            ):
                add(
                    "lambda",
                    key,
                    "AWS/Lambda",
                    metric,
                    lambda_dimensions,
                    "Sum",
                    "Count",
                    "sum",
                )
            add_average(
                "lambda",
                "duration_ms",
                "AWS/Lambda",
                "Duration",
                lambda_dimensions,
                "Milliseconds",
            )
            add(
                "lambda",
                "concurrent_executions",
                "AWS/Lambda",
                "ConcurrentExecutions",
                lambda_dimensions,
                "Maximum",
                "Count",
                "maximum",
            )

        api_id = os.getenv("NOVAMIND_MONITORING_API_ID", "")
        if api_id:
            api_dimensions = [{"Name": "ApiId", "Value": api_id}]
            for key, metric, unit in (
                ("requests", "Count", "Count"),
                ("client_errors", "4xx", "Count"),
                ("server_errors", "5xx", "Count"),
                ("data_processed", "DataProcessed", "Bytes"),
            ):
                add(
                    "api_gateway",
                    key,
                    "AWS/ApiGateway",
                    metric,
                    api_dimensions,
                    "Sum",
                    unit,
                    "sum",
                )
            for key, metric in (
                ("latency_ms", "Latency"),
                ("integration_latency_ms", "IntegrationLatency"),
            ):
                add_average(
                    "api_gateway",
                    key,
                    "AWS/ApiGateway",
                    metric,
                    api_dimensions,
                    "Milliseconds",
                )

        self._add_dynamodb_specifications(add, add_average)
        for key, metric, unit in (
            ("requests", "ResearchRequests", "Count"),
            ("successes", "ResearchSuccesses", "Count"),
            ("failures", "ResearchFailures", "Count"),
        ):
            add(
                "research",
                key,
                _METRIC_NAMESPACE,
                metric,
                _METRIC_DIMENSIONS,
                "Sum",
                unit,
                "sum",
            )
        add_average(
            "research",
            "latency_ms",
            _METRIC_NAMESPACE,
            "ResearchLatencyMilliseconds",
            _METRIC_DIMENSIONS,
            "Milliseconds",
        )
        return specifications

    def _add_dynamodb_specifications(
        self,
        add: Callable[..., None],
        add_average: Callable[..., None],
    ) -> None:
        tables = {
            "membership_table": (
                self._settings.membership_table_name,
                ("GetItem", "PutItem"),
            ),
            "document_lifecycle_table": (
                self._settings.document_lifecycle_table_name,
                ("GetItem", "PutItem", "UpdateItem", "Scan"),
            ),
        }
        for table_key, (table_name, operations) in tables.items():
            dimensions = [{"Name": "TableName", "Value": table_name}]
            for key, metric in (
                ("read_capacity_units", "ConsumedReadCapacityUnits"),
                ("write_capacity_units", "ConsumedWriteCapacityUnits"),
            ):
                add(
                    "dynamodb",
                    f"{table_key}_{key}",
                    "AWS/DynamoDB",
                    metric,
                    dimensions,
                    "Sum",
                    "Count",
                    "sum",
                )
            for operation in operations:
                latency_dimensions = [
                    {"Name": "TableName", "Value": table_name},
                    {"Name": "Operation", "Value": operation},
                ]
                add_average(
                    "dynamodb",
                    f"{table_key}_{operation.lower()}_latency_ms",
                    "AWS/DynamoDB",
                    "SuccessfulRequestLatency",
                    latency_dimensions,
                    "Milliseconds",
                )

    def _agentcore_dimensions(self) -> list[dict[str, str]] | None:
        metric_name = os.getenv("NOVAMIND_MONITORING_AGENTCORE_METRIC_NAME", "")
        if (
            not self._settings.agentcore_enabled
            or not self._settings.agentcore_runtime_arn
            or not metric_name
        ):
            return None
        return [
            {"Name": "Resource", "Value": self._settings.agentcore_runtime_arn},
            {"Name": "Operation", "Value": "InvokeAgentRuntime"},
            {"Name": "Name", "Value": metric_name},
        ]

    def _get_metric_pages(
        self,
        *,
        queries: Sequence[Mapping[str, Any]],
        start: datetime,
        end: datetime,
    ) -> list[Mapping[str, Any]] | None:
        if not queries:
            return []
        pages: list[Mapping[str, Any]] = []
        next_token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(_MAX_METRIC_PAGES):
            arguments: dict[str, Any] = {
                "MetricDataQueries": list(queries),
                "StartTime": start,
                "EndTime": end,
                "ScanBy": "TimestampAscending",
            }
            if next_token is not None:
                arguments["NextToken"] = next_token
            try:
                page = self._cloudwatch.get_metric_data(**arguments)
            except Exception:
                logger.warning(
                    "Admin monitoring metric query failed",
                    extra={
                        "event": "monitoring_query_failed",
                        "component": "cloudwatch",
                    },
                )
                return None
            if not isinstance(page, Mapping):
                return None
            pages.append(page)
            candidate = page.get("NextToken")
            if candidate is None:
                return pages
            if not isinstance(candidate, str) or not candidate or candidate in seen_tokens:
                return None
            seen_tokens.add(candidate)
            next_token = candidate
        return None

    @staticmethod
    def _query(
        identifier: str,
        namespace: str,
        metric_name: str,
        dimensions: Sequence[Mapping[str, str]],
        period: int,
        statistic: str,
    ) -> dict[str, Any]:
        return {
            "Id": identifier,
            "MetricStat": {
                "Metric": {
                    "Namespace": namespace,
                    "MetricName": metric_name,
                    "Dimensions": [dict(dimension) for dimension in dimensions],
                },
                "Period": period,
                "Stat": statistic,
            },
            "ReturnData": True,
        }

    @staticmethod
    def _metric_values(pages: Sequence[Mapping[str, Any]], identifier: str) -> list[float] | None:
        values: list[float] = []
        for page in pages:
            results = page.get("MetricDataResults")
            if not isinstance(results, list):
                return None
            matching = [
                result for result in results if isinstance(result, Mapping) and result.get("Id") == identifier
            ]
            if len(matching) != 1 or matching[0].get("StatusCode") != "Complete":
                return None
            page_values = matching[0].get("Values")
            if not isinstance(page_values, list):
                return None
            for value in page_values:
                if not isinstance(value, (int, float)) or not isfinite(value):
                    return None
                values.append(float(value))
        return values

    def _measurement(
        self,
        pages: Sequence[Mapping[str, Any]],
        identifier: str,
        *,
        unit: str,
        aggregation: str,
    ) -> dict[str, Any]:
        values = self._metric_values(pages, identifier)
        points = self._metric_points(pages, identifier)
        if values is None or points is None or not values:
            return {"available": False, "unit": unit, "datapoints": []}
        value = max(values) if aggregation == "maximum" else sum(values)
        return {
            "available": True,
            "unit": unit,
            "value": round(value, 4),
            "aggregation": aggregation,
            "datapoints": points,
        }

    def _metric_points(
        self, pages: Sequence[Mapping[str, Any]], identifier: str
    ) -> list[dict[str, Any]] | None:
        points: list[dict[str, Any]] = []
        for page in pages:
            results = page.get("MetricDataResults")
            if not isinstance(results, list):
                return None
            matching = [
                result for result in results if isinstance(result, Mapping) and result.get("Id") == identifier
            ]
            if len(matching) != 1 or matching[0].get("StatusCode") != "Complete":
                return None
            values = matching[0].get("Values")
            timestamps = matching[0].get("Timestamps")
            if (
                not isinstance(values, list)
                or not isinstance(timestamps, list)
                or len(values) != len(timestamps)
            ):
                return None
            for timestamp, value in zip(timestamps, values, strict=True):
                if not isinstance(value, (int, float)) or not isfinite(value):
                    return None
                if not isinstance(timestamp, datetime):
                    return None
                points.append(
                    {
                        "timestamp": self._timestamp(timestamp),
                        "value": round(float(value), 4),
                    }
                )
        return points

    @staticmethod
    def _finite_total(values: list[float] | None) -> float | None:
        if values is None:
            return None
        total = sum(values)
        return total if isfinite(total) else None

    @staticmethod
    def _whole_count(values: list[float] | None) -> int | None:
        total = CloudWatchAdminMonitoringService._finite_total(values)
        if total is None or total < 0 or not total.is_integer():
            return None
        return int(total)

    @staticmethod
    def _complete_outcome_counts(
        *, requests: int | None, successes: int | None, failures: int | None
    ) -> tuple[int, int] | None:
        if requests is None or requests < 0:
            return None
        if successes is None and failures is None:
            return None
        if successes is None:
            if failures is None or failures > requests:
                return None
            return requests - failures, failures
        if failures is None:
            if successes > requests:
                return None
            return successes, requests - successes
        if successes + failures != requests:
            return None
        return successes, failures

    def _finalise_services(self, services: dict[str, dict[str, Any]]) -> None:
        for service in services.values():
            metrics = service["metrics"]
            for key in tuple(metrics):
                if not key.endswith("_sum"):
                    continue
                base = key[:-4]
                sample_key = f"{base}_samples"
                if sample_key not in metrics:
                    continue
                numerator = metrics.pop(key)
                denominator = metrics.pop(sample_key)
                if (
                    not numerator.get("available")
                    or not denominator.get("available")
                    or denominator.get("value", 0) <= 0
                ):
                    metrics[base] = {
                        "available": False,
                        "unit": numerator.get("unit", ""),
                        "datapoints": [],
                    }
                    continue
                metrics[base] = self._weighted_measurement(numerator, denominator)
            values = list(metrics.values())
            service["available"] = any(metric.get("available") for metric in values)
            service["complete"] = bool(values) and all(metric.get("available") for metric in values)

    @staticmethod
    def _weighted_measurement(numerator: Mapping[str, Any], denominator: Mapping[str, Any]) -> dict[str, Any]:
        samples_by_timestamp = {
            point["timestamp"]: point["value"]
            for point in denominator.get("datapoints", [])
            if isinstance(point, Mapping)
        }
        points: list[dict[str, Any]] = []
        for point in numerator.get("datapoints", []):
            if not isinstance(point, Mapping):
                continue
            samples = samples_by_timestamp.get(point.get("timestamp"))
            if not isinstance(samples, (int, float)) or samples <= 0:
                continue
            points.append(
                {
                    "timestamp": point["timestamp"],
                    "value": round(float(point["value"]) / float(samples), 4),
                }
            )
        total_samples = denominator.get("value", 0)
        return {
            "available": bool(points) and isinstance(total_samples, (int, float)) and total_samples > 0,
            "unit": numerator.get("unit", ""),
            "value": round(float(numerator["value"]) / float(total_samples), 4),
            "aggregation": "weighted_average",
            "datapoints": points,
        }

    @staticmethod
    def _add_service_metadata(services: dict[str, dict[str, Any]]) -> None:
        metadata = {
            "agentcore": {"label": "AgentCore Runtime"},
            "bedrock": {
                "label": "Amazon Bedrock model metrics",
                "scope": "model_level",
                "disclaimer": ("Model-level AWS/Bedrock measurements are not exclusively NovaMind usage."),
            },
            "lambda": {"label": "Application Lambda"},
            "api_gateway": {"label": "Application API Gateway"},
            "dynamodb": {"label": "Authorized DynamoDB tables"},
            "research": {"label": "NovaMind private research"},
        }
        for name, detail in metadata.items():
            services.setdefault(name, {"available": False, "complete": False, "metrics": {}}).update(detail)

    @staticmethod
    def _research_summary_from_service(service: Mapping[str, Any], window: str) -> dict[str, Any]:
        metrics = service.get("metrics") if isinstance(service, Mapping) else None
        if not isinstance(metrics, Mapping):
            return {"available": False}
        requests = CloudWatchAdminMonitoringService._measurement_count(metrics.get("requests"))
        successes = CloudWatchAdminMonitoringService._measurement_count(metrics.get("successes"))
        failures = CloudWatchAdminMonitoringService._measurement_count(metrics.get("failures"))
        latency = metrics.get("latency_ms")
        completed = CloudWatchAdminMonitoringService._complete_outcome_counts(
            requests=requests, successes=successes, failures=failures
        )
        if (
            completed is None
            or not isinstance(latency, Mapping)
            or not latency.get("available")
            or not isinstance(latency.get("value"), (int, float))
        ):
            return {"available": False}
        success_count, failure_count = completed
        return {
            "available": True,
            "window": window,
            "request_count": requests,
            "success_count": success_count,
            "failure_count": failure_count,
            "average_latency_ms": latency["value"],
        }

    @staticmethod
    def _measurement_count(measurement: Any) -> int | None:
        if not isinstance(measurement, Mapping) or not measurement.get("available"):
            return None
        value = measurement.get("value")
        if not isinstance(value, (int, float)) or value < 0 or not float(value).is_integer():
            return None
        return int(value)

    @staticmethod
    def _metric_datum(name: str, value: float, unit: str) -> dict[str, Any]:
        return {
            "MetricName": name,
            "Dimensions": _METRIC_DIMENSIONS,
            "Value": value,
            "Unit": unit,
        }

    @staticmethod
    def _timestamp(value: datetime) -> str:
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _observability_unavailable(window: str) -> dict[str, Any]:
        return {
            "available": False,
            "window": window,
            "services": {},
            "research": {"available": False},
            "rag": {"available": False, "detail": "Not configured."},
        }
