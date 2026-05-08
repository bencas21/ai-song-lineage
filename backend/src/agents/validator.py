"""Source Validator agent (Agent 3).

Adversarial cross-model verification of Researcher chains. Uses Gemini 2.5 Pro
(deliberately a different model family from the Researcher's Claude) so the
two don't share biases — same-family validation tends to rubber-stamp.

Gemini's URL-context tool fetches every URL the Researcher cited, lets the
model check that the quote is actually on the page and actually supports the
claim. See docs/agent-specs.md → Agent 3 and src/prompts/validator.md.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from json_repair import repair_json

from src.services.llm import AnthropicClient, GeminiClient, LLMResult

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "validator.md"

DEFAULT_MODEL = "gemini-2.5-flash"

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    # Strip markdown fences anywhere in the text, not just at start/end
    text = re.sub(r"```(?:json)?\s*", "", text)
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # json-repair handles unescaped quotes inside string values, trailing commas, etc.
    try:
        repaired = repair_json(text, return_objects=True)
        if isinstance(repaired, dict):
            return repaired
    except Exception:
        pass
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            repaired = repair_json(m.group(0), return_objects=True)
            if isinstance(repaired, dict):
                return repaired
    raise json.JSONDecodeError("Could not extract valid JSON", text[:200], 0)


@dataclass
class ValidatorOutput:
    verifications: list[dict[str, Any]]
    chain_assessment: dict[str, Any]
    confidence: str
    notes: str
    raw_json: dict[str, Any]
    llm: LLMResult = field(repr=False)

    @property
    def overall(self) -> str:
        return self.chain_assessment.get("overall", "unknown")

    def verifications_for_step(self, step: int) -> list[dict[str, Any]]:
        return [v for v in self.verifications if v.get("chain_step") == step]


class SourceValidator:
    def __init__(
        self,
        client: GeminiClient | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._client = client or GeminiClient()
        self._model = model
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def validate(self, *, researcher_output: dict[str, Any]) -> ValidatorOutput:
        """Validate a complete Researcher output dict.

        `researcher_output` should be the full dict the Researcher returned —
        the `chain` array plus `terminates_at_origin`, `is_contested`,
        `confidence`, `notes`. The Validator only really needs `chain`, but
        passing the whole thing keeps the contract simple.
        """
        chain = researcher_output.get("chain", [])
        if not chain:
            raise ValueError("Researcher output has empty chain — nothing to validate.")

        # Gemini sees the whole thing as one prompt. The system instruction
        # carries the protocol; the user prompt carries the chain JSON.
        # Every URL in the chain is reachable via the url_context tool because
        # url_context is enabled and the URLs appear verbatim in the prompt.
        prompt = (
            "Validate the following Researcher output. Fetch every cited URL "
            "with your url_context tool, verify each quote, and produce the "
            "JSON described in your instructions.\n\n"
            "Researcher output:\n"
            f"{json.dumps(researcher_output, ensure_ascii=False, indent=2)}"
        )

        result = self._client.call(
            model=self._model,
            prompt=prompt,
            system=self._prompt,
            url_context=True,
            temperature=0.2,
            # NOTE: response_mime_type cannot be combined with url_context in Gemini.
            # _extract_json() handles parsing from freeform response.
        )

        try:
            data = _extract_json(result.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Validator returned non-JSON output (parse failed: {e}). "
                f"First 400 chars: {result.text[:400]!r}"
            ) from e

        return ValidatorOutput(
            verifications=data.get("verifications", []),
            chain_assessment=data.get("chain_assessment", {}),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            raw_json=data,
            llm=result,
        )


# web_fetch is free (token cost only); 20 fetches covers most chains with multiple steps.
_ANTHROPIC_VALIDATOR_TOOLS = [
    {
        "type": "web_fetch_20260209",
        "name": "web_fetch",
        "max_uses": 20,
        "max_content_tokens": 15000,
        "allowed_callers": ["direct"],
    },
]

DEFAULT_ANTHROPIC_VALIDATOR_MODEL = "claude-sonnet-4-6"


class AnthropicSourceValidator:
    """Source Validator backed by Claude Sonnet + web_fetch.

    Paired with GeminiLineageResearcher as the default cross-model validation
    pair. Claude Sonnet uses web_fetch (free beyond token cost) to fetch URLs
    and verify quotes, just as Gemini uses url_context.

    Returns the same ValidatorOutput as SourceValidator (Gemini).
    """

    def __init__(
        self,
        client: AnthropicClient | None = None,
        model: str = DEFAULT_ANTHROPIC_VALIDATOR_MODEL,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def validate(self, *, researcher_output: dict[str, Any]) -> ValidatorOutput:
        chain = researcher_output.get("chain", [])
        if not chain:
            raise ValueError("Researcher output has empty chain — nothing to validate.")

        user_message = (
            "Validate the following Researcher output. Fetch every cited URL "
            "with your web_fetch tool, verify each quote, and produce the "
            "JSON described in your instructions.\n\n"
            "Researcher output:\n"
            f"{json.dumps(researcher_output, ensure_ascii=False, indent=2)}"
        )

        result = self._client.call(
            model=self._model,
            user=user_message,
            system=self._prompt,
            max_tokens=8000,
            cache_system=True,
            tools=_ANTHROPIC_VALIDATOR_TOOLS,
            temperature=0.2,
        )

        try:
            data = _extract_json(result.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Anthropic Validator returned non-JSON output (parse failed: {e}). "
                f"First 400 chars: {result.text[:400]!r}"
            ) from e

        return ValidatorOutput(
            verifications=data.get("verifications", []),
            chain_assessment=data.get("chain_assessment", {}),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            raw_json=data,
            llm=result,
        )
