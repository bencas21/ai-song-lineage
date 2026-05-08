"""Element Decomposer agent (Agent 1).

Given a song's title + artist (+ optional year hint), returns 3-8 structural
elements that characterize the song. Pre-fetches Wikipedia/Genius context so
the LLM extracts from real documentation rather than recalling from training data.

See docs/agent-specs.md → Agent 1 for the full spec, and
src/prompts/decomposer.md for the system prompt.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.services.llm import AnthropicClient, LLMResult

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "decomposer.md"

# Haiku is the default — with pre-fetched context, decomposition is an
# extraction task that doesn't require expensive reasoning. Falls back to
# Sonnet if no context is retrieved (recall mode needs more intelligence).
DEFAULT_MODEL = "claude-haiku-4-5"
FALLBACK_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_TOKENS = 2048

# JSON Schema for structured output — eliminates markdown fences / preamble.
_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "song": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "title": {"type": "string"},
                "artist": {"type": "string"},
                "year": {"type": ["integer", "null"]},
                "album": {"type": ["string", "null"]},
                "kind": {"type": "string"},
            },
            "required": ["title", "artist", "year", "album", "kind"],
        },
        "elements": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string"},
                    "description": {"type": "string"},
                    "role": {"type": "string"},
                },
                "required": ["name", "category", "description", "role"],
            },
        },
        "confidence": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["song", "elements", "confidence", "notes"],
}

# Tools for the pre-fetch call (web_search + web_fetch to grab context).
_PREFETCH_TOOLS = [
    {
        "type": "web_search_20260209",
        "name": "web_search",
        "max_uses": 2,
        "blocked_domains": ["grokipedia.com"],
        "allowed_callers": ["direct"],
    },
    {
        "type": "web_fetch_20260209",
        "name": "web_fetch",
        "max_uses": 2,
        "max_content_tokens": 8000,
        "allowed_callers": ["direct"],
    },
]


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
    prefetch_llm: LLMResult | None = field(default=None, repr=False)


def _load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


# Match a JSON object even if the model wraps it in ```json fences or adds
# preamble. Greedy match across the whole response, then we json.loads.
_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    # Strip markdown fences anywhere in the text, not just at start/end
    text = re.sub(r"```(?:json)?\s*", "", text)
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
        skip_prefetch: bool = False,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._max_tokens = max_tokens
        self._prompt = _load_prompt()
        self._skip_prefetch = skip_prefetch

    def _prefetch_context(
        self, song_title: str, song_artist: str, song_year_hint: int | None
    ) -> tuple[str | None, LLMResult | None]:
        """Use web_search + web_fetch to grab the song's Wikipedia/Genius page.

        Returns (context_text, llm_result) or (None, None) on failure.
        The context_text is a summary of production details extracted by the
        prefetch model.
        """
        year_str = f" ({song_year_hint})" if song_year_hint else ""
        query = (
            f'Search for the Wikipedia article about the song "{song_title}" by '
            f"{song_artist}{year_str}. Then fetch the Wikipedia page and extract:\n"
            "1. Samples used (any documented samples from other songs — include source song, artist, year)\n"
            "2. Named instruments, hardware, or software (e.g. TR-808, Minimoog, Auto-Tune, specific synths)\n"
            "3. Production techniques with documented origins (e.g. 'vocoder effect', 'Phil Spector Wall of Sound')\n"
            "4. Documented influences the artist has explicitly cited for this song\n\n"
            "DO NOT include:\n"
            "- Session musician names or performer credits (e.g. 'John Smith on guitar')\n"
            "- Producer names without a specific technique (e.g. 'Produced by Max Martin')\n"
            "- Key signatures, BPM, time signatures, chart positions\n"
            "- Genre labels or aesthetic descriptions\n\n"
            "Return ONLY the extracted facts as a bullet-point list. "
            "If you cannot find a Wikipedia article for this specific song, "
            "search for the song on Genius or any music database and extract "
            "whatever production details you can find.\n\n"
            "If you find nothing at all, respond with: NO_CONTEXT_FOUND"
        )
        try:
            result = self._client.call(
                model="claude-haiku-4-5",
                user=query,
                max_tokens=2000,
                tools=_PREFETCH_TOOLS,
            )
            text = result.text.strip()
            if "NO_CONTEXT_FOUND" in text or not text:
                return None, result
            return text, result
        except Exception as e:
            log.warning("Decomposer pre-fetch failed: %s", e)
            return None, None

    def decompose(
        self,
        *,
        song_title: str,
        song_artist: str,
        song_year_hint: int | None = None,
        extra_context: str | None = None,
    ) -> DecomposerOutput:
        # Pre-fetch production context from Wikipedia/Genius
        prefetch_context = None
        prefetch_llm = None
        if not self._skip_prefetch and not extra_context:
            prefetch_context, prefetch_llm = self._prefetch_context(
                song_title, song_artist, song_year_hint
            )

        # Choose model: use configured model if context is available,
        # upgrade to Sonnet if no context (recall mode needs more intelligence)
        model = self._model
        if not prefetch_context and not extra_context and model == DEFAULT_MODEL:
            model = FALLBACK_MODEL
            log.info(
                "No pre-fetch context for '%s' — upgrading to %s for recall mode",
                song_title, FALLBACK_MODEL,
            )

        # Build the context section
        context_parts = []
        if prefetch_context:
            context_parts.append(
                "## Production context (from web research — treat as factual ground truth)\n\n"
                f"{prefetch_context}\n\n"
                "USE THIS CONTEXT AS A FACT-CHECK:\n"
                "- If the context documents a sample, named instrument, or credited "
                "influence, include it as an element (it's verified).\n"
                "- Do NOT claim samples or gear credits that contradict or go beyond "
                "what this context documents.\n"
                "- IGNORE session musician credits — 'X played guitar' is NOT an element. "
                "Only include if the context names a TECHNIQUE they brought (e.g. "
                "'Nile Rodgers Chic-style funk comping').\n"
                "- Do NOT extract key signatures, BPM, chart positions, or release "
                "metadata as elements — these are NOT traceable elements.\n"
                "- DO use your own music knowledge to identify production techniques, "
                "vocal styles, flow patterns, and drum programming that the context "
                "doesn't cover. The context grounds factual claims; it does not limit "
                "your technique identification."
            )
        if extra_context:
            context_parts.append(f"## Additional context\n\n{extra_context}")

        combined_context = "\n\n".join(context_parts) if context_parts else None

        user_payload: dict[str, Any] = {
            "song_title": song_title,
            "song_artist": song_artist,
            "song_year_hint": song_year_hint,
        }
        if combined_context:
            user_payload["context"] = combined_context

        user_message = (
            "Decompose this song. Return ONLY the JSON object specified in the system prompt.\n\n"
            f"Input:\n{json.dumps(user_payload, indent=2)}"
        )

        result = self._client.call(
            model=model,
            user=user_message,
            system=self._prompt,
            max_tokens=self._max_tokens,
            cache_system=True,
            temperature=0.3,
            output_schema=_OUTPUT_SCHEMA,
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
            prefetch_llm=prefetch_llm,
        )
