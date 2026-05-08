"""Lineage Researcher agent (Agent 2).

Given a (song, element) pair, traces the element's lineage backward through
time to a documented origin. Uses Anthropic's server-side web_search and
web_fetch tools — the API executes those tools internally; no client loop needed.

See docs/agent-specs.md → Agent 2 for the full spec, and
src/prompts/researcher.md for the system prompt.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from json_repair import repair_json

from src.services.llm import AnthropicClient, GeminiClient, LLMResult

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "researcher.md"
GEMINI_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "researcher_gemini.md"

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_TOKENS = 8000

DEFAULT_GEMINI_MODEL = "gemini-2.5-pro"

# Server-side tools. web_fetch is free (token cost only); web_search is $0.01/req.
# max_content_tokens=10000 captures the full text of most journalism/interviews
# (typical articles are 1500-3000 tokens). 40000 was billing us for full Wikipedia
# pages we mostly didn't need.
TOOLS = [
    {
        "type": "web_search_20260209",
        "name": "web_search",
        "max_uses": 6,
        "blocked_domains": ["grokipedia.com"],
        "allowed_callers": ["direct"],
    },
    {
        "type": "web_fetch_20260209",
        "name": "web_fetch",
        "max_uses": 10,
        "max_content_tokens": 10000,
        "allowed_callers": ["direct"],
    },
]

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
class ResearcherOutput:
    """Parsed researcher result.

    `chain` is ordered step 1 (input song) → step N (origin).
    `interpretive_lineage` captures contextual connections that didn't meet the
    strict evidence bar but are still useful for display.
    `llm` carries raw cost/token/duration data.
    """
    chain: list[dict[str, Any]]
    terminates_at_origin: bool
    is_contested: bool
    confidence: str
    notes: str
    interpretive_lineage: list[dict[str, Any]]
    evidence_gaps: list[dict[str, Any]]
    searched_queries: list[str]
    raw_json: dict[str, Any]
    llm: LLMResult = field(repr=False)


class LineageResearcher:
    def __init__(
        self,
        client: AnthropicClient | None = None,
        model: str = DEFAULT_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._max_tokens = max_tokens
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def research(
        self,
        *,
        element: dict[str, Any],
        song_context: dict[str, Any],
        known_origin_hints: list[str] | None = None,
    ) -> ResearcherOutput:
        """Trace the lineage of `element` from `song_context` back to an origin.

        Args:
            element: dict with at least `name`, `category`, `description`.
            song_context: dict with at least `title`, `artist`, `year`.
            known_origin_hints: optional list of strings the model can use as
                starting points (e.g. "Antares Auto-Tune released 1997").
        """
        payload: dict[str, Any] = {
            "element": element,
            "song_context": song_context,
        }
        if known_origin_hints:
            payload["known_origin_hints"] = known_origin_hints

        user_message = (
            "Trace the lineage of this element. Return ONLY the JSON object "
            "specified in the system prompt.\n\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
        )

        last_error: Exception | None = None
        last_parse_error: json.JSONDecodeError | None = None
        result = None
        for attempt in range(1, 3):  # up to 2 attempts
            if attempt > 1 and last_parse_error is not None:
                e = last_parse_error
                text = result.text if result else ""
                if text.strip().startswith("{"):
                    # JSON started but was malformed inside — likely unescaped quotes
                    context = text[max(0, e.pos - 80): e.pos + 80] if e.pos else text[:200]
                    retry_prefix = (
                        "IMPORTANT: Your previous response was a JSON object but it was "
                        "malformed and could not be parsed. The parse error was: "
                        f'"{e.msg}" near position {e.pos}. Context around the error: '
                        f"{context!r}\n\n"
                        "The most common cause is an unescaped double-quote character "
                        'inside a JSON string value — for example a `quote` field that '
                        'contains `"` must escape those as `\\"`. Fix the JSON and return '
                        "ONLY the corrected JSON object.\n\n"
                    )
                else:
                    retry_prefix = (
                        "IMPORTANT: Your previous response contained prose before the JSON "
                        "object. Return ONLY the JSON — no text before `{`, no text after `}`.\n\n"
                    )
            else:
                retry_prefix = ""
            result = self._client.call(
                model=self._model,
                user=retry_prefix + user_message,
                system=self._prompt,
                max_tokens=self._max_tokens,
                cache_system=True,
                tools=TOOLS,
                temperature=0.7,
            )
            try:
                data = _extract_json(result.text)
                break
            except json.JSONDecodeError as e:
                last_parse_error = e
                last_error = ValueError(
                    f"Researcher returned non-JSON output (parse failed: {e}). "
                    f"First 400 chars: {result.text[:400]!r}"
                )
        else:
            raise last_error  # type: ignore[misc]

        return ResearcherOutput(
            chain=data.get("chain", []),
            terminates_at_origin=data.get("terminates_at_origin", False),
            is_contested=data.get("is_contested", False),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            interpretive_lineage=data.get("interpretive_lineage", []),
            evidence_gaps=data.get("evidence_gaps", []),
            searched_queries=data.get("searched_queries", []),
            raw_json=data,
            llm=result,
        )


_TRUSTED_DOMAINS = {"en.wikipedia.org", "www.whosampled.com", "genius.com"}

# Status codes that definitively indicate a dead/gone page.
_DEAD_STATUS_CODES = {404, 410, 451}


def _resolve_url(url: str, timeout: int = 8) -> str:
    """Follow HTTP redirects to canonicalize a Vertex AI redirect URL."""
    try:
        resp = requests.head(url, allow_redirects=True, timeout=timeout,
                             headers={"User-Agent": "Mozilla/5.0"})
        return resp.url
    except Exception:
        return url


def _url_is_live(url: str, timeout: int = 6) -> bool:
    """Return False if the URL is definitively dead (404/410/network failure).

    Skips the check for trusted high-availability domains (Wikipedia etc.) to
    avoid unnecessary latency. Returns True on ambiguous responses (403, 429,
    paywalls) so the Validator makes the final call rather than silently
    dropping potentially valid sources.
    """
    from urllib.parse import urlparse
    domain = urlparse(url).netloc
    if domain in _TRUSTED_DOMAINS:
        return True
    try:
        resp = requests.head(
            url, allow_redirects=True, timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        return resp.status_code not in _DEAD_STATUS_CODES
    except Exception:
        return False  # network failure = treat as dead


def _drop_dead_sources(chain: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove sources with definitively dead URLs; drop steps left with none.

    Only hard-dead responses (404/410/network failure) are dropped. Paywalls
    and bot-blocks (403/429) are left for the Validator to judge.
    """
    filtered: list[dict[str, Any]] = []
    for step in chain:
        if step.get("step") == 1:
            filtered.append(step)
            continue
        live_sources = [
            s for s in step.get("sources", [])
            if _url_is_live(s.get("url", ""))
        ]
        if not live_sources and step.get("sources"):
            # All sources dead — drop this step and stop the chain here.
            break
        step = dict(step)
        step["sources"] = live_sources
        filtered.append(step)
    return filtered


def _parse_rendered_content_urls(html: str) -> dict[str, str]:
    """Extract {title → canonical_url} from search_entry_point.rendered_content HTML."""
    urls: dict[str, str] = {}
    for m in re.finditer(r'href=["\']([^"\']+)["\'][^>]*>([^<]+)<', html):
        href, title = m.group(1), m.group(2).strip()
        if href.startswith("http") and "vertexaisearch" not in href and "googleapis" not in href:
            urls[title] = href
    return urls


def _build_grounding_url_map(raw_response: object) -> dict[str, str]:
    """Build {redirect_uri → canonical_url} from Gemini grounding metadata.

    Gemini's grounding chunks carry internal Vertex AI redirect URIs. The
    rendered_content HTML in search_entry_point embeds the real canonical URLs
    with human-readable titles. Cross-referencing chunk.web.title → HTML anchor
    text yields a stable redirect→canonical mapping without any HTTP requests.
    """
    url_map: dict[str, str] = {}
    try:
        candidates = getattr(raw_response, "candidates", None)
        if not candidates:
            return url_map
        gm = candidates[0].grounding_metadata
        if not gm:
            return url_map
        title_to_url: dict[str, str] = {}
        sep = getattr(gm, "search_entry_point", None)
        if sep and getattr(sep, "rendered_content", None):
            title_to_url = _parse_rendered_content_urls(sep.rendered_content)
        for chunk in (getattr(gm, "grounding_chunks", None) or []):
            web = getattr(chunk, "web", None)
            if not web:
                continue
            uri = getattr(web, "uri", None)
            title = getattr(web, "title", None)
            if uri and title:
                canonical = title_to_url.get(title)
                if canonical:
                    url_map[uri] = canonical
    except Exception:
        pass
    return url_map


def _resolve_chain_urls(
    chain: list[dict[str, Any]],
    url_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve grounding redirect URLs in every source across the chain in-place.

    Uses grounding metadata map first (no HTTP cost). Falls back to a HEAD
    request only for Vertex AI redirect URLs not covered by the map.
    """
    url_map = url_map or {}
    for step in chain:
        for src in step.get("sources", []):
            raw = src.get("url", "")
            if not raw:
                continue
            if raw in url_map:
                src["url"] = url_map[raw]
            elif "vertexaisearch" in raw or "grounding-api-redirect" in raw:
                src["url"] = _resolve_url(raw)
    return chain


class GeminiLineageResearcher:
    """Lineage Researcher using Gemini 3.1 Pro with Google Search grounding.

    Functionally identical to LineageResearcher but uses Gemini's native
    google_search grounding (free ≤1500 queries/day) instead of Anthropic's
    $0.01/query web_search. Cost is token-only: ~$2.00/M input vs $3/M for Sonnet.

    Returns the same ResearcherOutput as LineageResearcher.
    """

    def __init__(
        self,
        client: GeminiClient | None = None,
        model: str = DEFAULT_GEMINI_MODEL,
    ) -> None:
        self._client = client or GeminiClient()
        self._model = model
        self._prompt = GEMINI_PROMPT_PATH.read_text(encoding="utf-8")

    def research(
        self,
        *,
        element: dict[str, Any],
        song_context: dict[str, Any],
        known_origin_hints: list[str] | None = None,
    ) -> ResearcherOutput:
        """Trace the lineage of `element` from `song_context` back to an origin."""
        payload: dict[str, Any] = {
            "element": element,
            "song_context": song_context,
        }
        if known_origin_hints:
            payload["known_origin_hints"] = known_origin_hints

        user_message = (
            "Trace the lineage of this element. Return ONLY the JSON object "
            "specified in the system prompt.\n\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
        )

        last_error: Exception | None = None
        last_parse_error: json.JSONDecodeError | None = None
        result = None
        for attempt in range(1, 4):  # up to 3 attempts
            if attempt > 1 and last_parse_error is not None:
                e = last_parse_error
                text = result.text if result else ""
                if text.strip().startswith("{"):
                    context = text[max(0, e.pos - 80): e.pos + 80] if e.pos else text[:200]
                    retry_prefix = (
                        "IMPORTANT: Your previous response was a JSON object but it was "
                        "malformed and could not be parsed. The parse error was: "
                        f'"{e.msg}" near position {e.pos}. Context around the error: '
                        f"{context!r}\n\n"
                        "The most common cause is an unescaped double-quote character "
                        'inside a JSON string value — for example a `quote` field that '
                        'contains `"` must escape those as `\\"`. Fix the JSON and return '
                        "ONLY the corrected JSON object.\n\n"
                    )
                else:
                    retry_prefix = (
                        "IMPORTANT: Your previous response was empty or not valid JSON. "
                        "Return ONLY a JSON object — no text before `{`, no text after `}`.\n\n"
                    )
            else:
                retry_prefix = ""

            # Sample elements are straightforward ("does X sample Y?") —
            # use lower thinking budget to save cost.
            category = element.get("category", "")
            thinking = 4096 if category == "sample" else 8192

            result = self._client.call(
                model=self._model,
                prompt=retry_prefix + user_message,
                system=self._prompt,
                google_search=True,
                url_context=True,
                temperature=0.7,
                response_mime_type="application/json",
                thinking_budget=thinking,
            )
            try:
                data = _extract_json(result.text)
                break
            except json.JSONDecodeError as e:
                last_parse_error = e
                last_error = ValueError(
                    f"Gemini Researcher returned non-JSON output (parse failed: {e}). "
                    f"First 400 chars: {result.text[:400]!r}"
                )
        else:
            raise last_error  # type: ignore[misc]

        # Resolve Vertex AI grounding redirect URLs → canonical source URLs,
        # then drop any sources that are definitively dead (404/410/gone).
        url_map = _build_grounding_url_map(result.raw)
        chain = _resolve_chain_urls(data.get("chain", []), url_map)
        chain = _drop_dead_sources(chain)
        data["chain"] = chain

        return ResearcherOutput(
            chain=chain,
            terminates_at_origin=data.get("terminates_at_origin", False),
            is_contested=data.get("is_contested", False),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            interpretive_lineage=data.get("interpretive_lineage", []),
            evidence_gaps=data.get("evidence_gaps", []),
            searched_queries=data.get("searched_queries", []),
            raw_json=data,
            llm=result,
        )