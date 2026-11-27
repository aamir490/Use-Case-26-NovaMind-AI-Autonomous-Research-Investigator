from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import Mock

import pytest
from botocore.session import Session
from botocore.validate import validate_parameters

from agent import build_research_agent, research_agent
from bedrock import create_bedrock_model
from config import Settings
from errors import ModelConfigurationError, ResearchFailed, StrandsCompatibilityError
from rag.models import BedrockRetrievalRequest
from research_state import ResearchJob
from strands_runtime import create_limited_agent
from strands_tools import ToolExecutionBudget, build_strands_research_tools


@dataclass
class FakeModel:
    model_id: str
    region_name: str
    temperature: float
    max_tokens: int
    boto_client_config: Any | None = None


@dataclass
class FakeResponse:
    content: str
    stop_reason: str


class FakeAgent:
    created: list[FakeAgent] = []

    def __init__(self, *, model: Any, tools: list[Any], system_prompt: str) -> None:
        self.model = model
        self.tools = tools
        self.system_prompt = system_prompt
        self.invocation_limits: dict[str, int] | None = None
        self.__class__.created.append(self)

    def __call__(self, _: str, *, limits: dict[str, int]) -> FakeResponse:
        self.invocation_limits = limits
        if "assess supplied evidence" in self.system_prompt:
            return FakeResponse(
                content='{"status":"supported","explanation":"evidence is relevant"}',
                stop_reason="end_turn",
            )

        tools = {tool.__name__: tool for tool in self.tools}
        tools["create_research_note"](
            source="https://one.example",
            finding="one",
            evidence="evidence one",
        )
        tools["create_research_note"](
            source="https://two.example",
            finding="two",
            evidence="evidence two",
        )
        return FakeResponse(
            content="# Research report\n- Evidence-assessed finding",
            stop_reason="end_turn",
        )


class BudgetLimitedPrimaryAgent(FakeAgent):
    def __call__(self, prompt: str, *, limits: dict[str, int]) -> FakeResponse:
        result = super().__call__(prompt, limits=limits)
        if "assess supplied evidence" not in self.system_prompt:
            return FakeResponse(content=result.content, stop_reason="limit_total_tokens")
        return result


class NoLimitsInvocationAgent:
    def __init__(self, *, model: Any, tools: list[Any], system_prompt: str) -> None:
        self.model = model
        self.tools = tools
        self.system_prompt = system_prompt

    def __call__(self, _: str) -> FakeResponse:
        return FakeResponse(content="# Report", stop_reason="end_turn")


class RetryAwareAgent:
    def __init__(self, *, model: Any, tools: list[Any], system_prompt: str, retry_strategy: Any) -> None:
        self.retry_strategy = retry_strategy


def test_bedrock_model_configuration_uses_region_and_controls() -> None:
    settings = Settings(
        bedrock_model_id="example.model-id",
        aws_region="us-east-1",
        bedrock_temperature=0.2,
        bedrock_max_tokens=1024,
    )

    model = create_bedrock_model(settings=settings, model_class=FakeModel)

    assert model.model_id == "example.model-id"
    assert model.region_name == "us-east-1"
    assert model.temperature == 0.2
    assert model.max_tokens == 1024
    assert model.boto_client_config.connect_timeout == 3
    assert model.boto_client_config.read_timeout == 25
    assert model.boto_client_config.retries["total_max_attempts"] == 2


def test_bedrock_model_requires_explicit_model_id() -> None:
    with pytest.raises(ModelConfigurationError):
        create_bedrock_model(settings=Settings(), model_class=FakeModel)


def test_installed_bedrock_sdk_shapes_with_fake_client(monkeypatch: pytest.MonkeyPatch) -> None:
    from strands.models import BedrockModel

    session_factory = Mock()
    monkeypatch.setattr("boto3.Session", session_factory)
    model = create_bedrock_model(
        settings=Settings(bedrock_model_id="offline-test-model"),
        model_class=BedrockModel,
    )
    schemas = Session()
    request = model.format_request([{"role": "user", "content": [{"text": "Offline question"}]}])
    operation = schemas.get_service_model("bedrock-runtime").operation_model("ConverseStream")
    validate_parameters(request, operation.input_shape)
    session_factory.return_value.client.assert_called_once()
    assert session_factory.return_value.client.return_value.method_calls == []

    retrieval_request = BedrockRetrievalRequest(
        knowledge_base_id="KB12345678",
        query_text="Offline question",
        number_of_results=5,
        metadata_filters=(
            ("tenant_id", "tenant-a"),
            ("owner_id", "owner-a"),
            ("document_status", "authorized"),
        ),
    )
    operation = schemas.get_service_model("bedrock-agent-runtime").operation_model("Retrieve")
    validate_parameters(retrieval_request.to_bedrock_payload(), operation.input_shape)
    validate_parameters(
        {
            "retrievalResults": [
                {
                    "content": {"text": "Offline fixture"},
                    "location": {"type": "S3", "s3Location": {"uri": "s3://offline-fixture/document.txt"}},
                    "metadata": {
                        "tenant_id": "tenant-a",
                        "owner_id": "owner-a",
                        "document_id": "document-a",
                        "document_status": "authorized",
                    },
                    "score": 1.0,
                }
            ]
        },
        operation.output_shape,
    )


def test_strands_tools_are_job_bound_and_validate_inputs() -> None:
    job = ResearchJob()
    tools = build_strands_research_tools(
        job,
        model=FakeModel(
            "model",
            "us-east-1",
            0.1,
            512,
        ),
        agent_factory=FakeAgent,
        tool_decorator=lambda function: function,
    )
    tool_map = {tool.__name__: tool for tool in tools}

    invalid = tool_map["create_research_note"](source="", finding="claim", evidence="evidence")
    assert invalid["error"]["code"] == "invalid_tool_arguments"

    saved = tool_map["create_research_note"](
        source="https://source.example",
        finding="claim",
        evidence="evidence",
    )
    assert saved["note"]["note_id"] == job.notes()[0].note_id
    assert job.supported_notes()[0].note_id == job.notes()[0].note_id


def test_agent_model_retries_are_explicitly_bounded() -> None:
    agent = create_limited_agent(
        RetryAwareAgent,
        model=object(),
        tools=[],
        system_prompt="bounded",
        retry_attempts=2,
        retry_initial_delay_seconds=1,
        retry_max_delay_seconds=2,
    )
    assert agent.retry_strategy._max_attempts == 2
    assert agent.retry_strategy._initial_delay == 1
    assert agent.retry_strategy._max_delay == 2


def test_agent_constructor_and_main_invocation_limits_are_distinct() -> None:
    FakeAgent.created.clear()
    settings = Settings(
        bedrock_model_id="example.model-id",
        max_agent_turns=3,
        max_total_tokens=3000,
        max_output_tokens=700,
    )

    def fake_model_factory(*, settings: Settings) -> FakeModel:
        return FakeModel("example.model-id", settings.aws_region, 0.1, 512)

    agent = build_research_agent(
        ResearchJob(),
        settings=settings,
        model_factory=fake_model_factory,
        agent_factory=FakeAgent,
        tool_decorator=lambda function: function,
    )
    assert isinstance(agent, FakeAgent)
    assert agent.invocation_limits is None

    result = research_agent(
        "security research",
        settings=settings,
        model_factory=fake_model_factory,
        agent_factory=FakeAgent,
        tool_decorator=lambda function: function,
    )

    primary_agent = next(
        agent for agent in reversed(FakeAgent.created) if "NovaMind AI" in agent.system_prompt
    )
    assert primary_agent.invocation_limits == {
        "turns": 3,
        "total_tokens": 3000,
        "output_tokens": 700,
    }
    assert result.report.startswith("# Research report")
    assert len(result.notes) == 2


def test_invalid_invocation_api_fails_closed() -> None:
    with pytest.raises(StrandsCompatibilityError):
        research_agent(
            "security research",
            settings=Settings(bedrock_model_id="example.model-id"),
            model_factory=lambda **_: FakeModel(
                "model",
                "us-east-1",
                0.1,
                512,
            ),
            agent_factory=NoLimitsInvocationAgent,
            tool_decorator=lambda function: function,
        )


def test_nested_evidence_agent_receives_stricter_invocation_limits() -> None:
    FakeAgent.created.clear()
    settings = Settings(
        max_evidence_agent_turns=1,
        max_evidence_total_tokens=900,
        max_evidence_output_tokens=200,
    )
    job = ResearchJob()
    tools = build_strands_research_tools(
        job,
        model=FakeModel(
            "model",
            "us-east-1",
            0.1,
            512,
        ),
        agent_factory=FakeAgent,
        settings=settings,
        tool_decorator=lambda function: function,
    )

    tool_map = {tool.__name__: tool for tool in tools}
    tool_map["create_research_note"](
        source="https://source.example",
        finding="claim",
        evidence="evidence",
    )

    evidence_agent = FakeAgent.created[-1]
    assert evidence_agent.invocation_limits == {
        "turns": 1,
        "total_tokens": 900,
        "output_tokens": 200,
    }


def test_limit_stop_reason_cannot_complete_research() -> None:
    settings = Settings(bedrock_model_id="example.model-id")

    with pytest.raises(ResearchFailed):
        research_agent(
            "security research",
            settings=settings,
            model_factory=lambda **_: FakeModel(
                "model",
                "us-east-1",
                0.1,
                512,
            ),
            agent_factory=BudgetLimitedPrimaryAgent,
            tool_decorator=lambda function: function,
        )


def test_tool_execution_budget_blocks_extra_tool_calls_without_network() -> None:
    job = ResearchJob()
    budget = ToolExecutionBudget(max_tool_calls=1, max_evidence_assessments=1)
    tools = build_strands_research_tools(
        job,
        model=FakeModel("model", "us-east-1", 0.1, 512),
        agent_factory=FakeAgent,
        settings=Settings(max_research_steps=1),
        tool_decorator=lambda function: function,
        execution_budget=budget,
    )
    tool_map = {tool.__name__: tool for tool in tools}

    first = tool_map["fetch_approved_webpage"]("https://example.com")
    second = tool_map["fetch_approved_webpage"]("https://example.com")

    assert first["error"]["code"] == "webpage_fetch_disabled"
    assert second["error"]["code"] == "tool_execution_limit_reached"
