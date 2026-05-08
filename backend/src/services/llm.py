"""LLM client wrappers with cost tracking.

Wraps the Anthropic and Google Gemini SDKs with a uniform `LLMResult` return
type that records tokens, cost, and duration. Designed so agents in later
phases can call these without thinking about pricing math, and so the
orchestrator can sum costs against the per-submission cap.

Anthropic calls support prompt caching via the `cache_system` flag — pass a
long, stable system prompt and it gets a `cache_control: ephemeral` marker on
its last block, so subsequent agent calls in the same session pay ~0.1× for
the cached prefix.

Server-side tools (web_search, web_fetch) are supported via the `tools`
parameter on `AnthropicClient.call()`. The API executes these tools internally
— no client-side loop is needed.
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

# Web search: $10 per 1000 requests. Web fetch: no additional charge.
WEB_SEARCH_PRICE_PER_REQUEST = 0.01

# Gemini pricing (USD per 1M tokens). Output price includes thinking tokens.
GEMINI_PRICING: dict[str, dict[str, float]] = {
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},  # ≤200k ctx tier
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50},
    "gemini-3.1-pro-preview": {"input": 2.00, "output": 12.00},
    "gemini-3-pro-preview": {"input": 2.00, "output": 12.00},
}

# Google Search grounding: free ≤1500 requests/day, then $35/1000 grounded prompts.
# Each API call with google_search=True or url_context=True = 1 grounded prompt.
GROUNDING_PRICE_PER_REQUEST = 0.035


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
    web_search_requests: int = 0
    web_fetch_requests: int = 0
    grounding_requests: int = 0  # Gemini Google Search grounding calls (free ≤1500/day)
    raw: object = field(default=None, repr=False)


def _anthropic_cost(model: str, usage, web_search_requests: int = 0) -> float:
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
    ) / 1_000_000 + web_search_requests * WEB_SEARCH_PRICE_PER_REQUEST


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
        tools: list[dict] | None = None,
        temperature: float | None = None,
        output_schema: dict | None = None,
    ) -> LLMResult:
        """Single-turn call. `cache_system=True` adds an ephemeral cache_control
        marker on the system prompt — only worth doing when system is large
        (≥4096 tokens for Claude 4-family) and reused across multiple calls.
        Cache TTL is 1 hour (vs. default 5 min) so caches survive full pipeline runs.

        `tools` accepts Anthropic server-side tool definitions (e.g.,
        web_search, web_fetch). The API executes these server-side — no
        client-side loop is needed.

        `output_schema` accepts a JSON Schema dict to force structured JSON
        output via Claude's output_config. Cannot be combined with tools.
        """
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": user}],
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        if system:
            if cache_system:
                kwargs["system"] = [
                    {
                        "type": "text",
                        "text": system,
                        "cache_control": {"type": "ephemeral", "ttl": "1h"},
                    }
                ]
            else:
                kwargs["system"] = system
        if thinking:
            kwargs["thinking"] = {"type": "adaptive"}
        if tools:
            kwargs["tools"] = tools
        if output_schema and not tools:
            kwargs["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": output_schema,
                }
            }

        start = time.monotonic()
        resp = self._client.messages.create(**kwargs)
        duration_ms = int((time.monotonic() - start) * 1000)

        text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
        usage = resp.usage

        stu = getattr(usage, "server_tool_use", None)
        web_search_req = int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        web_fetch_req = int(getattr(stu, "web_fetch_requests", 0) or 0) if stu else 0

        return LLMResult(
            text=text,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
            cost_usd=_anthropic_cost(model, usage, web_search_req),
            duration_ms=duration_ms,
            web_search_requests=web_search_req,
            web_fetch_requests=web_fetch_req,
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
        url_context: bool = False,
        google_search: bool = False,
        temperature: float | None = None,
        response_mime_type: str | None = None,
        thinking_budget: int | None = None,
    ) -> LLMResult:
        """Single-turn Gemini call.

        `url_context=True` enables Gemini's URL-context tool: any URL that
        appears in the prompt can be fetched by the model and its content
        used as context. Used by the Validator to verify Researcher sources.

        `google_search=True` enables Gemini's Google Search grounding: the
        model can perform live searches. Free up to 1,500 requests/day via
        Google AI Studio; monitor `grounding_requests` on the result object
        to track daily burn.

        `response_mime_type="application/json"` forces Gemini to return valid
        JSON — eliminates markdown fences and preamble that break parsing.

        `thinking_budget=N` enables Gemini's thinking mode. The model uses up
        to N thinking tokens before responding, improving chain quality.
        Thinking tokens are billed at the output token rate.
        """
        from google.genai import types

        config_kwargs: dict = {}
        if system:
            config_kwargs["system_instruction"] = system
        if temperature is not None:
            config_kwargs["temperature"] = temperature
        if response_mime_type:
            config_kwargs["response_mime_type"] = response_mime_type
        if thinking_budget is not None:
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_budget=thinking_budget
            )
        tools_list = []
        if url_context:
            tools_list.append(types.Tool(url_context=types.UrlContext()))
        if google_search:
            tools_list.append(types.Tool(google_search=types.GoogleSearch()))
        if tools_list:
            config_kwargs["tools"] = tools_list
        config = types.GenerateContentConfig(**config_kwargs) if config_kwargs else None

        # Retry on transient errors (503/429/400) and empty responses (safety block or
        # quota exhaustion that returns 200 but no text). Up to 5 attempts with exponential
        # backoff: 15s, 30s, 60s, 120s. 429 rate limits need longer waits.
        # 400 INVALID_ARGUMENT is included because Gemini occasionally returns it
        # transiently even when parameters are valid.
        start = time.monotonic()
        for _attempt in range(5):
            try:
                resp = self._client.models.generate_content(
                    model=model, contents=prompt, config=config
                )
            except Exception as exc:
                msg = str(exc)
                is_transient = (
                    "503" in msg or "429" in msg or "400" in msg
                    or "UNAVAILABLE" in msg or "RESOURCE_EXHAUSTED" in msg
                    or "INVALID_ARGUMENT" in msg
                )
                if is_transient and _attempt < 4:
                    wait = min(15 * (2 ** _attempt), 120)  # 15s, 30s, 60s, 120s
                    time.sleep(wait)
                    continue
                raise
            # Treat empty text as a retriable condition (blocked or transient quota).
            if not (resp.text or "").strip() and _attempt < 4:
                wait = min(15 * (2 ** _attempt), 120)
                time.sleep(wait)
                continue
            break
        else:
            finish_reason = ""
            if resp.candidates:
                finish_reason = str(getattr(resp.candidates[0], "finish_reason", ""))
            raise RuntimeError(
                f"Gemini returned empty text after 5 attempts "
                f"(finish_reason={finish_reason!r}; may be a safety block or quota issue)"
            )
        duration_ms = int((time.monotonic() - start) * 1000)

        usage = resp.usage_metadata
        in_tok = usage.prompt_token_count or 0
        # SDK schema says response_token_count but runtime type GenerateContentResponseUsageMetadata
        # uses candidates_token_count — try both for forward compatibility.
        out_tok = (
            getattr(usage, "response_token_count", None)
            or getattr(usage, "candidates_token_count", None)
            or 0
        )
        # Thinking tokens (when thinking_budget is set) are billed at output rate.
        thinking_tok = getattr(usage, "thinking_token_count", None) or 0
        pricing = GEMINI_PRICING.get(model, {"input": 0.0, "output": 0.0})
        token_cost = (
            in_tok * pricing["input"]
            + out_tok * pricing["output"]
            + thinking_tok * pricing["output"]
        ) / 1_000_000

        grounding_req = 0
        if resp.candidates:
            gm = resp.candidates[0].grounding_metadata
            if gm and gm.web_search_queries:
                grounding_req = len(gm.web_search_queries)

        # Grounding cost: $35/1000 grounded prompts once free tier exceeded.
        # Each API call with google_search/url_context = 1 grounded prompt.
        grounding_cost = GROUNDING_PRICE_PER_REQUEST if (google_search or url_context) else 0.0
        cost = token_cost + grounding_cost

        return LLMResult(
            text=resp.text or "",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            duration_ms=duration_ms,
            grounding_requests=grounding_req,
            raw=resp,
        )
