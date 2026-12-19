"""LLM clients behind one interface: complete_json(system, user, schema) -> dict.

groq (default, free tier) and openai use the OpenAI-compatible Chat Completions API with strict
JSON-schema structured output. anthropic uses forced tool use. mock is the offline rule-based extractor.
"""

import json
import time
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.core.config import Settings, get_settings
from app.core.errors import DocError, ErrorCode

Role = Literal["extract", "classify"]


@dataclass
class LlmUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    models: set[str] = field(default_factory=set)

    def add(self, model: str, inp: int, out: int, latency: float) -> None:
        self.calls += 1
        self.input_tokens += inp
        self.output_tokens += out
        self.latency_s += latency
        self.models.add(model)

    def as_dict(self) -> dict:
        return {"calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "latency_s": round(self.latency_s, 3), "models": sorted(self.models)}


class LlmClient(Protocol):
    provider: str
    usage: LlmUsage

    def complete_json(self, system: str, user: str, schema: dict, name: str, role: Role = "extract") -> dict: ...


class OpenAICompatClient:
    """Groq or OpenAI. Both accept response_format={"type": "json_schema", strict: true}."""

    def __init__(self, provider: str, api_key: str, base_url: str | None, models: dict[str, str], s: Settings):
        from openai import OpenAI

        self.provider = provider
        self.models = models
        self.usage = LlmUsage()
        # The SDK retries 408/409/429/5xx and connection errors with exponential backoff.
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=s.llm_timeout_s,
                             max_retries=s.llm_max_retries)

    def complete_json(self, system: str, user: str, schema: dict, name: str, role: Role = "extract") -> dict:
        import openai

        model = self.models[role]
        t0 = time.perf_counter()
        try:
            resp = self.client.chat.completions.create(
                model=model,
                temperature=0,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_schema",
                                 "json_schema": {"name": name, "schema": schema, "strict": True}},
            )
        except openai.APITimeoutError as e:
            raise DocError(ErrorCode.LLM_TIMEOUT, f"{self.provider} timed out") from e
        except openai.APIError as e:
            raise DocError(ErrorCode.LLM_ERROR, f"{self.provider} error: {e}") from e
        u = resp.usage
        self.usage.add(model, getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0,
                       time.perf_counter() - t0)
        content = resp.choices[0].message.content or ""
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            raise DocError(ErrorCode.LLM_ERROR, "Model returned invalid JSON") from e


class AnthropicClient:
    """Claude via forced tool use: the tool's input_schema is the extraction schema."""

    def __init__(self, api_key: str, models: dict[str, str], s: Settings):
        import anthropic

        self.provider = "anthropic"
        self.models = models
        self.usage = LlmUsage()
        self.client = anthropic.Anthropic(api_key=api_key, timeout=s.llm_timeout_s, max_retries=s.llm_max_retries)

    def complete_json(self, system: str, user: str, schema: dict, name: str, role: Role = "extract") -> dict:
        import anthropic

        model = self.models[role]
        t0 = time.perf_counter()
        try:
            resp = self.client.messages.create(
                model=model,
                max_tokens=8192,
                temperature=0,
                system=system,
                tools=[{"name": name, "description": "Return the structured result.", "input_schema": schema}],
                tool_choice={"type": "tool", "name": name},
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.APITimeoutError as e:
            raise DocError(ErrorCode.LLM_TIMEOUT, "anthropic timed out") from e
        except anthropic.APIError as e:
            raise DocError(ErrorCode.LLM_ERROR, f"anthropic error: {e}") from e
        self.usage.add(model, resp.usage.input_tokens, resp.usage.output_tokens, time.perf_counter() - t0)
        for block in resp.content:
            if block.type == "tool_use":
                return dict(block.input)
        raise DocError(ErrorCode.LLM_ERROR, "Model returned no tool call")


class MockLlmClient:
    """Deterministic, offline. Routes by schema name to the rule-based implementations."""

    provider = "mock"

    def __init__(self):
        self.usage = LlmUsage()

    def complete_json(self, system: str, user: str, schema: dict, name: str, role: Role = "extract") -> dict:
        from app.extract import rules

        self.usage.add("rules", 0, 0, 0.0)
        if name == "invoice_extraction":
            return rules.extract_rules(user.split("\n", 2)[-1])
        if name == "page_boundary":
            prev, _, curr = user.partition("CURRENT PAGE (start):")
            return rules.classify_boundary_rules(prev, curr)
        if name == "column_mapping":
            return {}
        raise DocError(ErrorCode.LLM_ERROR, f"mock has no handler for {name}")


def get_llm_client(provider: str | None = None) -> LlmClient:
    s = get_settings()
    provider = provider or s.llm_provider
    if provider == "mock":
        return MockLlmClient()
    if provider == "groq":
        if not s.groq_api_key:
            raise DocError(ErrorCode.LLM_NOT_CONFIGURED, "GROQ_API_KEY is not set")
        return OpenAICompatClient("groq", s.groq_api_key, s.groq_base_url,
                                  {"extract": s.groq_extract_model, "classify": s.groq_classify_model}, s)
    if provider == "openai":
        if not s.openai_api_key:
            raise DocError(ErrorCode.LLM_NOT_CONFIGURED, "OPENAI_API_KEY is not set")
        return OpenAICompatClient("openai", s.openai_api_key, None,
                                  {"extract": s.openai_extract_model, "classify": s.openai_classify_model}, s)
    if provider == "anthropic":
        if not s.anthropic_api_key:
            raise DocError(ErrorCode.LLM_NOT_CONFIGURED, "ANTHROPIC_API_KEY is not set")
        return AnthropicClient(s.anthropic_api_key,
                               {"extract": s.anthropic_extract_model, "classify": s.anthropic_classify_model}, s)
    raise DocError(ErrorCode.LLM_NOT_CONFIGURED, f"Unknown LLM provider '{provider}'")
