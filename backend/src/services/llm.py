"""LLM client wrappers with cost tracking.

Wraps the Anthropic and Google Gemini SDKs with a uniform `LLMResult` return
type that records tokens, cost, and duration. Designed so agents in later
phases can call these without thinking about pricing math, and so the
orchestrator can sum costs against the per-submission cap.

Anthropic calls support prompt caching via the `cache_system` flag — pass a
long, stable system prompt and it gets a `cache_control: ephemeral` marker on
its last block, so subsequent agent calls in the same session pay ~0.1× for
the cached prefix.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import anthropic

from src.config import settings

# Pricing per 1M tokens (USD). Update when Anthropic / Google publish changes.
# Cache-write ≈ 1.25× input, cache-read ≈ 0.1× input (5-min ephemeral TTL).
ANTHROPIC_PRICING: dict[str, dict[str, float]] = {
    "claude-opus-4-7":   {"input": 5.00, "output": 25.00, "cache_write": 6.25, "cache_read": 0.50},
    "claude-opus-4-6":   {"input": 5.00, "output": 25.00, "cache_write": 6.25, "cache_read": 0.50},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "cache_write": 3.75, "cache_read": 0.30},
    "claude-haiku-4-5":  {"input": 1.00, "output":  5.00, "cache_write": 1.25, "cache_read": 0.10},
}

# Gemini 2.5 Pro pricing (≤200k context tier, USD per 1M tokens).
GEMINI_PRICING: dict[str, dict[str, float]] = {
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
}


@dataclass
class LLMResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0
    raw: object = field(default=None, repr=False)


def _anthropic_cost(model: str, usage) -> float:
    pricing = ANTHROPIC_PRICING.get(model)
    if pricing is None:
        return 0.0
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (
        usage.input_tokens * pricing["input"]
        + usage.output_tokens * pricing["output"]
        + cache_write * pricing["cache_write"]
        + cache_read * pricing["cache_read"]
    ) / 1_000_000


class AnthropicClient:
    def __init__(self) -> None:
        if not settings.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set in .env")
        self._client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    def call(
        self,
        *,
        model: str,
        user: str,
        system: str | None = None,
        max_tokens: int = 16000,
        thinking: bool = False,
        cache_system: bool = False,
    ) -> LLMResult:
        """Single-turn call. `cache_system=True` adds an ephemeral cache_control
        marker on the system prompt — only worth doing when system is large
        (≥4096 tokens for Claude 4-family) and reused across multiple calls.
        """
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": user}],
        }
        if system:
            if cache_system:
                kwargs["system"] = [
                    {
                        "type": "text",
                        "text": system,
                        "cache_control": {"type": "ephemeral"},
                    }
                ]
            else:
                kwargs["system"] = system
        if thinking:
            kwargs["thinking"] = {"type": "adaptive"}

        start = time.monotonic()
        resp = self._client.messages.create(**kwargs)
        duration_ms = int((time.monotonic() - start) * 1000)

        text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
        usage = resp.usage
        return LLMResult(
            text=text,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            cost_usd=_anthropic_cost(model, usage),
            duration_ms=duration_ms,
            raw=resp,
        )


class GeminiClient:
    def __init__(self) -> None:
        if not settings.google_api_key:
            raise RuntimeError("GOOGLE_API_KEY is not set in .env")
        # Lazy import — keeps Anthropic-only scripts from requiring google-genai.
        from google import genai

        self._client = genai.Client(api_key=settings.google_api_key)

    def call(
        self,
        *,
        model: str,
        prompt: str,
        system: str | None = None,
    ) -> LLMResult:
        from google.genai import types

        config = None
        if system:
            config = types.GenerateContentConfig(system_instruction=system)

        start = time.monotonic()
        resp = self._client.models.generate_content(
            model=model, contents=prompt, config=config
        )
        duration_ms = int((time.monotonic() - start) * 1000)

        usage = resp.usage_metadata
        in_tok = usage.prompt_token_count or 0
        out_tok = usage.candidates_token_count or 0
        pricing = GEMINI_PRICING.get(model, {"input": 0.0, "output": 0.0})
        cost = (in_tok * pricing["input"] + out_tok * pricing["output"]) / 1_000_000

        return LLMResult(
            text=resp.text or "",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            duration_ms=duration_ms,
            raw=resp,
        )
