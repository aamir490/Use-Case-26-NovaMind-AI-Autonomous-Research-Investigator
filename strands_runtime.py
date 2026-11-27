"""Strict Strands SDK compatibility and per-invocation control helpers."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from errors import StrandsCompatibilityError


@dataclass(frozen=True, slots=True)
class InvocationLimits:
    turns: int
    total_tokens: int
    output_tokens: int

    def as_dict(self) -> dict[str, int]:
        return {
            "turns": self.turns,
            "total_tokens": self.total_tokens,
            "output_tokens": self.output_tokens,
        }


REQUIRED_CONSTRUCTOR_PARAMETERS = frozenset({"model", "tools", "system_prompt"})
SUCCESSFUL_STOP_REASONS = frozenset({"end_turn", "stop_sequence"})


def load_strands_agent_class() -> Callable[..., Any]:
    """Lazy import so module startup never loads or invokes an AWS model."""
    try:
        from strands import Agent
    except ImportError as exc:
        from errors import ProviderUnavailable

        raise ProviderUnavailable() from exc
    return Agent


def _parameters(callable_object: Callable[..., Any]) -> dict[str, inspect.Parameter]:
    try:
        return dict(inspect.signature(callable_object).parameters)
    except (TypeError, ValueError) as exc:
        raise StrandsCompatibilityError() from exc


def create_limited_agent(
    agent_factory: Callable[..., Any],
    *,
    model: Any,
    tools: list[Any],
    system_prompt: str,
    retry_attempts: int = 2,
    retry_initial_delay_seconds: int = 1,
    retry_max_delay_seconds: int = 2,
) -> Any:
    """Construct a Strands Agent using only documented constructor arguments."""
    parameters = _parameters(agent_factory)
    if not REQUIRED_CONSTRUCTOR_PARAMETERS.issubset(parameters):
        raise StrandsCompatibilityError()

    arguments: dict[str, Any] = {"model": model, "tools": tools, "system_prompt": system_prompt}
    if "retry_strategy" in parameters:
        from strands import ModelRetryStrategy

        arguments["retry_strategy"] = ModelRetryStrategy(
            max_attempts=retry_attempts,
            initial_delay=retry_initial_delay_seconds,
            max_delay=retry_max_delay_seconds,
        )
    return agent_factory(**arguments)


def invoke_limited_agent(
    agent: Any,
    prompt: str,
    *,
    limits: InvocationLimits,
) -> Any:
    """Invoke only if the public call API explicitly accepts a limits argument.

    The documented Strands 1.63.0 synchronous contract takes a prompt and a
    limits dictionary with turns, total_tokens, and output_tokens entries.
    """
    parameters = _parameters(agent)
    if "limits" not in parameters:
        raise StrandsCompatibilityError()
    return agent(prompt, limits=limits.as_dict())


async def invoke_limited_agent_async(
    agent: Any,
    prompt: str,
    *,
    limits: InvocationLimits,
) -> Any:
    """Async-compatible wrapper for callers that receive an awaitable result."""
    result = invoke_limited_agent(agent, prompt, limits=limits)
    if inspect.isawaitable(result):
        return await result
    return result


def stop_reason(response: Any) -> str | None:
    """Read the documented AgentResult stop reason without provider calls."""
    value = getattr(response, "stop_reason", None)
    if value is None:
        return None
    raw = getattr(value, "value", value)
    return str(raw).strip().lower() or None


def completed_without_budget_exhaustion(response: Any) -> bool:
    """Only explicit successful terminal reasons can mark research successful."""
    return stop_reason(response) in SUCCESSFUL_STOP_REASONS
