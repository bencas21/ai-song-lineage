"""Element Decomposer agent (Agent 1).

Given a song's title + artist (+ optional year hint + extra context), returns
3-8 structural elements that characterize the song. Pure music-knowledge
reasoning — no web access.

See docs/agent-specs.md → Agent 1 for the full spec, and
src/prompts/decomposer.md for the system prompt.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.services.llm import AnthropicClient, LLMResult

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "decomposer.md"

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_TOKENS = 2048


@dataclass
class DecomposerOutput:
    """Parsed decomposer result. `raw_json` is the dict the model returned;
    `llm` is the raw LLMResult so callers can pull cost/tokens/duration."""
    song: dict[str, Any]
    elements: list[dict[str, Any]]
    confidence: str
    notes: str
    raw_json: dict[str, Any]
    llm: LLMResult = field(repr=False)


def _load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


# Match a JSON object even if the model wraps it in ```json fences or adds
# preamble. Greedy match across the whole response, then we json.loads.
_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        # Strip leading and trailing fences if present.
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = _JSON_BLOCK_RE.search(text)
        if not m:
            raise
        return json.loads(m.group(0))


class ElementDecomposer:
    def __init__(
        self,
        client: AnthropicClient | None = None,
        model: str = DEFAULT_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._max_tokens = max_tokens
        self._prompt = _load_prompt()

    def decompose(
        self,
        *,
        song_title: str,
        song_artist: str,
        song_year_hint: int | None = None,
        extra_context: str | None = None,
    ) -> DecomposerOutput:
        user_payload = {
            "song_title": song_title,
            "song_artist": song_artist,
            "song_year_hint": song_year_hint,
            "extra_context": extra_context,
        }
        user_message = (
            "Decompose this song. Return ONLY the JSON object specified in the system prompt.\n\n"
            f"Input:\n{json.dumps(user_payload, indent=2)}"
        )

        result = self._client.call(
            model=self._model,
            user=user_message,
            system=self._prompt,
            max_tokens=self._max_tokens,
            cache_system=True,
        )

        try:
            data = _extract_json(result.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Decomposer returned non-JSON output (parse failed: {e}). "
                f"First 400 chars: {result.text[:400]!r}"
            ) from e

        return DecomposerOutput(
            song=data.get("song", {}),
            elements=data.get("elements", []),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            raw_json=data,
            llm=result,
        )
