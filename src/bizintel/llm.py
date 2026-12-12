"""Thin layer between the pipeline and Claude.

Pipeline steps depend on the `LLMClient` protocol, not on the SDK, so tests run offline with
`FakeLLM` and recorded answers. `AnthropicLLM` is the real implementation.

Structured answers use the Messages API's structured outputs (`output_config.format` with a JSON
schema); the result is then validated by the caller's Pydantic model. Current models reject forced
`tool_choice` and assistant prefill, so neither is used.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class LLMError(Exception):
    """The model call failed or returned something unusable."""


class LLMRefusal(LLMError):
    """The model declined the request (stop_reason == "refusal")."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    web_searches: int = 0
    calls: int = 0

    def add(self, other: Usage) -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))


class LLMClient(Protocol):
    model: str

    def structured(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        effort: Effort = "low",
        max_tokens: int = 4_000,
    ) -> tuple[dict[str, Any], Usage]:
        """Return the JSON object the model produced for `schema`, plus token usage."""
        ...


class AnthropicLLM:
    """Real client. Credentials come from ANTHROPIC_API_KEY (or `ant auth login`)."""

    def __init__(self, model: str, client: Any | None = None) -> None:
        self.model = model
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self._client = client

    def structured(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        effort: Effort = "low",
        max_tokens: int = 4_000,
    ) -> tuple[dict[str, Any], Usage]:
        import anthropic

        try:
            resp = self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={
                    "effort": effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
            )
        except anthropic.APIConnectionError as e:
            raise LLMError(f"cannot reach the Anthropic API: {e}") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e

        usage = Usage(
            input_tokens=resp.usage.input_tokens or 0,
            output_tokens=resp.usage.output_tokens or 0,
            cache_read_input_tokens=getattr(resp.usage, "cache_read_input_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(resp.usage, "cache_creation_input_tokens", 0) or 0,
            calls=1,
        )
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise LLMRefusal(f"model declined the request: {details}")
        if resp.stop_reason == "max_tokens":
            raise LLMError(f"answer cut off at max_tokens={max_tokens}")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise LLMError("model returned no text block")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"model returned invalid JSON: {e}") from e
        if not isinstance(data, dict):
            raise LLMError("model returned JSON that is not an object")
        return data, usage


@dataclass
class FakeLLM:
    """Offline stand-in. `responder` maps the user message to the JSON answer."""

    responder: Callable[[str], dict[str, Any]]
    model: str = "fake-model"
    calls: list[dict[str, Any]] = field(default_factory=list)

    def structured(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        effort: Effort = "low",
        max_tokens: int = 4_000,
    ) -> tuple[dict[str, Any], Usage]:
        self.calls.append({"system": system, "user": user, "schema": schema, "effort": effort})
        return self.responder(user), Usage(input_tokens=500, output_tokens=100, calls=1)
