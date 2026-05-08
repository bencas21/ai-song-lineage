"""Editor / Critic agent (Agent 5).

Adversarial reviewer that reads the Integrator diff, the validated Researcher
chain, and the original Decomposer output, then issues approve | needs_review |
reject. Hostile prompt; uses Sonnet. No tools — pure structured reasoning.

approve_for_auto_apply is only set True when verdict=approve AND no high-severity
issues exist. The orchestrator uses this flag to decide whether to apply the diff
automatically or route to human review.

See docs/agent-specs.md -> Agent 5 and src/prompts/editor.md.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.services.llm import AnthropicClient, LLMResult

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "editor.md"

DEFAULT_MODEL = "claude-sonnet-4-6"

# JSON Schema for structured output — eliminates markdown fences / preamble.
_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "needs_review", "reject"]},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "severity": {"type": "string", "enum": ["high", "medium", "minor"]},
                    "location": {"type": "string"},
                    "concern": {"type": "string"},
                },
                "required": ["severity", "location", "concern"],
            },
        },
        "summary": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["verdict", "issues", "summary", "confidence"],
}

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


@dataclass
class EditorOutput:
    verdict: str  # approve | needs_review | reject
    approve_for_auto_apply: bool
    issues: list[dict[str, Any]]
    summary: str
    confidence: str
    raw_json: dict[str, Any]
    llm: LLMResult = field(repr=False)

    @property
    def high_severity_issues(self) -> list[dict[str, Any]]:
        return [i for i in self.issues if i.get("severity") == "high"]

    @property
    def issue_count_by_severity(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for issue in self.issues:
            s = issue.get("severity", "unknown")
            counts[s] = counts.get(s, 0) + 1
        return counts


class DiffEditor:
    def __init__(
        self,
        client: AnthropicClient | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def edit(
        self,
        *,
        diff: dict[str, Any],
        validated_chain: list[dict[str, Any]],
        decomposer_output: dict[str, Any] | None = None,
    ) -> EditorOutput:
        """Review a graph diff and return a verdict.

        Args:
            diff: Integrator output (raw_json).
            validated_chain: Researcher chain with Validator verifications merged
                into each step's sources.
            decomposer_output: Original Decomposer output (optional but
                recommended — enables element drift detection).
        """
        payload: dict[str, Any] = {
            "diff": diff,
            "validated_chain": validated_chain,
        }
        if decomposer_output is not None:
            payload["decomposer_output"] = decomposer_output

        user_message = (
            "Review this graph diff and return your verdict as JSON. "
            "Return ONLY the JSON object described in your instructions.\n\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
        )

        result = self._client.call(
            model=self._model,
            user=user_message,
            system=self._prompt,
            max_tokens=4096,
            cache_system=True,
            temperature=0.3,
            output_schema=_OUTPUT_SCHEMA,
        )

        try:
            data = _extract_json(result.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Editor returned non-JSON output (parse failed: {e}). "
                f"First 400 chars: {result.text[:400]!r}"
            ) from e

        verdict = data.get("verdict", "reject")
        issues = data.get("issues", [])
        has_high = any(i.get("severity") == "high" for i in issues)
        # Enforce the contract: auto-apply only when verdict=approve AND clean.
        approve_for_auto_apply = (verdict == "approve") and not has_high

        return EditorOutput(
            verdict=verdict,
            approve_for_auto_apply=approve_for_auto_apply,
            issues=issues,
            summary=data.get("summary", ""),
            confidence=data.get("confidence", "low"),
            raw_json=data,
            llm=result,
        )
