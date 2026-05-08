"""Graph Integrator agent (Agent 4).

Takes a validated Researcher chain and produces a graph diff: which songs and
elements to match against existing DB rows vs. create new, plus the lineage
edges with sources.

Uses Haiku (cheap, fast) because the decision is mostly pattern-matching on
structured data — no web access needed. The orchestrator pre-fetches DB
candidates via pg_trgm similarity before calling this agent.

See docs/agent-specs.md → Agent 4 and src/prompts/integrator.md.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from json_repair import repair_json
from sqlalchemy import text

from src.db.session import SessionLocal
from src.services.embedding import cosine_similarity, embed_batch
from src.services.llm import AnthropicClient, LLMResult

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "integrator.md"

DEFAULT_MODEL = "claude-haiku-4-5"

# JSON Schema for structured output — eliminates markdown fences / preamble.
# Kept intentionally loose on lineage_edges/node_elements (just "array") because
# the Integrator's edge/source sub-objects are deeply nested and vary in shape.
_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "nodes": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "match_existing": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "chain_step": {"type": "integer"},
                            "existing_node_id": {"type": "integer"},
                            "match_confidence": {"type": "string"},
                        },
                        "required": ["chain_step", "existing_node_id", "match_confidence"],
                    },
                },
                "create_new": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "chain_step": {"type": "integer"},
                            "title": {"type": "string"},
                            "artist": {"type": ["string", "null"]},
                            "year": {"type": ["integer", "null"]},
                            "kind": {"type": "string"},
                            "description": {"type": ["string", "null"]},
                            "metadata": {"type": ["object", "null"]},
                        },
                        "required": ["chain_step", "title", "artist", "year", "kind", "description", "metadata"],
                    },
                },
            },
            "required": ["match_existing", "create_new"],
        },
        "elements": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "match_existing": {"type": "array"},
                "create_new": {"type": "array"},
            },
            "required": ["match_existing", "create_new"],
        },
        "node_elements": {"type": "array"},
        "lineage_edges": {"type": "array"},
        "confidence": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["nodes", "elements", "node_elements", "lineage_edges", "confidence", "notes"],
}

# pg_trgm similarity threshold for song matching (title+artist is surface text).
_TRGM_THRESHOLD = 0.15

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    # Strip markdown fences anywhere in the text, not just at start/end
    text = re.sub(r"```(?:json)?\s*", "", text)
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # json-repair handles trailing commas, missing commas, truncated output, etc.
    try:
        repaired = repair_json(text, return_objects=True)
        if isinstance(repaired, dict):
            return repaired
    except Exception:
        pass
    # Last resort: extract first {...} block and try again
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            repaired = repair_json(m.group(0), return_objects=True)
            if isinstance(repaired, dict):
                return repaired
    raise json.JSONDecodeError("Could not extract valid JSON", raw, 0)


def fetch_candidates(chain: list[dict[str, Any]], element: dict[str, Any]) -> dict[str, Any]:
    """Fetch DB candidates for each chain step.

    Returns a dict matching the `db_candidates` key in the Integrator's input:
        {
            "nodes": [{"candidate_for_step": N, "matches": [...]}],
            "elements": [{"candidate_for_step": 1, "matches": [...]}],
        }

    Nodes are matched by `title || ' ' || coalesce(artist, '')` via pg_trgm
    (surface text works well for proper names). Artist/instrument nodes use a
    lower threshold (0.10) since short names have high trgm variance.
    Elements are matched by semantic embedding cosine similarity —
    name+description captures meaning that trigrams miss.
    """
    node_sql = text("""
        SELECT
            id, slug, title, artist, year, kind,
            similarity(lower(title || ' ' || coalesce(artist, '')), lower(:query)) AS sim
        FROM nodes
        ORDER BY sim DESC
        LIMIT 5
    """)

    all_elements_sql = text("""
        SELECT id, slug, name, category, description
        FROM elements
    """)

    with SessionLocal() as session:
        node_candidates = []
        for step in chain:
            n = step.get("step")
            if n is None:
                continue
            # Backward compat: accept both node_title/node_artist and song_title/song_artist
            title = step.get("node_title", step.get("song_title", ""))
            artist = step.get("node_artist", step.get("song_artist", ""))
            query = f"{title} {artist}".strip()
            rows = session.execute(node_sql, {"query": query}).mappings().all()
            matches = [
                {
                    "id": r["id"],
                    "slug": r["slug"],
                    "title": r["title"],
                    "artist": r["artist"],
                    "year": r["year"],
                    "kind": r["kind"],
                    "similarity": round(float(r["sim"]), 3),
                }
                for r in rows
                if float(r["sim"]) >= _TRGM_THRESHOLD
            ]
            node_candidates.append({"candidate_for_step": n, "matches": matches})

        all_elem_rows = list(session.execute(all_elements_sql).mappings().all())

    # Semantic embedding similarity for elements (one batched API call).
    elem_name = element.get("name", "")
    elem_desc = element.get("description", "")
    query_text = f"{elem_name} — {elem_desc}" if elem_desc else elem_name

    elem_matches: list[dict[str, Any]] = []
    if all_elem_rows:
        candidate_texts = [
            f"{r['name']} — {r['description']}" if r["description"] else r["name"]
            for r in all_elem_rows
        ]
        # Asymmetric retrieval: query vs document task_types improve match quality.
        query_vec = embed_batch([query_text], task_type="RETRIEVAL_QUERY")[0]
        doc_embeddings = embed_batch(candidate_texts, task_type="RETRIEVAL_DOCUMENT")
        sims = [cosine_similarity(query_vec, ev) for ev in doc_embeddings]

        ranked = sorted(zip(sims, all_elem_rows), key=lambda x: -x[0])[:5]
        elem_matches = [
            {
                "id": r["id"],
                "slug": r["slug"],
                "name": r["name"],
                "category": r["category"],
                "description": r["description"],
                "similarity": round(sim, 3),
            }
            for sim, r in ranked
        ]

    return {
        "nodes": node_candidates,
        "elements": [{"candidate_for_step": 1, "matches": elem_matches}],
    }


def merge_verifications(
    chain: list[dict[str, Any]],
    verifications: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge Validator verifications into the Researcher chain's sources.

    Returns a new chain list with each source annotated with validator fields:
    `validator_status`, `fetched_ok`, `claim_supported`, `validator_notes`.
    """
    # Index verifications by (chain_step, source_index) for O(1) lookup.
    vmap: dict[tuple[int, int], dict[str, Any]] = {}
    for v in verifications:
        key = (v.get("chain_step"), v.get("source_index"))
        vmap[key] = v

    merged = []
    for step in chain:
        new_step = dict(step)
        new_sources = []
        for i, src in enumerate(step.get("sources", [])):
            new_src = dict(src)
            v = vmap.get((step.get("step"), i))
            if v:
                new_src["validator_status"] = v.get("validator_status", "unverified")
                new_src["fetched_ok"] = v.get("fetched_ok", False)
                new_src["claim_supported"] = v.get("claim_supported", False)
                new_src["validator_notes"] = v.get("validator_notes", "")
            else:
                new_src.setdefault("validator_status", "unverified")
            new_sources.append(new_src)
        new_step["sources"] = new_sources
        merged.append(new_step)
    return merged


@dataclass
class IntegratorOutput:
    nodes_match: list[dict[str, Any]]
    nodes_create: list[dict[str, Any]]
    elements_match: list[dict[str, Any]]
    elements_create: list[dict[str, Any]]
    node_elements: list[dict[str, Any]]
    lineage_edges: list[dict[str, Any]]
    confidence: str
    notes: str
    raw_json: dict[str, Any]
    llm: LLMResult = field(repr=False)


class GraphIntegrator:
    def __init__(
        self,
        client: AnthropicClient | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._client = client or AnthropicClient()
        self._model = model
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    def integrate(
        self,
        *,
        validated_chain: list[dict[str, Any]],
        db_candidates: dict[str, Any],
        researched_element: dict[str, Any],
        is_contested: bool = False,
        researcher_notes: str = "",
    ) -> IntegratorOutput:
        """Produce a graph diff from a validated chain and DB candidates.

        Args:
            validated_chain: Researcher chain with Validator verifications merged
                into each step's sources (via merge_verifications).
            db_candidates: Output of fetch_candidates().
            researched_element: The element being traced (name, category, description).
            is_contested: Whether the Researcher flagged the chain as contested.
            researcher_notes: Top-level notes from the Researcher (documents contested
                alternatives, dead-end explanations, caveats). Passed through to the
                diff's notes field when is_contested is true.
        """
        payload = {
            "researched_element": researched_element,
            "is_contested": is_contested,
            "validated_chain": validated_chain,
            "db_candidates": db_candidates,
        }
        if researcher_notes:
            payload["researcher_notes"] = researcher_notes

        user_message = (
            "Produce the graph diff for this validated lineage chain. "
            "Return ONLY the JSON object described in your instructions.\n\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
        )

        result = self._client.call(
            model=self._model,
            user=user_message,
            system=self._prompt,
            max_tokens=4096,
            cache_system=True,
            temperature=0.2,
        )

        try:
            data = _extract_json(result.text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Integrator returned non-JSON output (parse failed: {e}). "
                f"First 400 chars: {result.text[:400]!r}"
            ) from e

        # Backward compat: accept both 'nodes' and 'songs' keys from LLM output
        nodes = data.get("nodes", data.get("songs", {}))
        elements = data.get("elements", {})

        # Hard floor: reject model-hallucinated element IDs (those not in the
        # candidates list default to 0.0 via `.get(eid, 0.0)`). Real candidates
        # have embedding cosine scores ≥ 0.55 in music-domain text, so 0.30
        # only catches truly bogus IDs, not borderline semantic matches.
        _ELEMENT_FLOOR = 0.30
        elem_sim_by_id: dict[int, float] = {
            m["id"]: m["similarity"]
            for m in (
                db_candidates.get("elements", [{}])[0].get("matches", [])
                if db_candidates.get("elements") else []
            )
        }
        elements_match_raw = elements.get("match_existing", [])
        elements_create_raw = list(elements.get("create_new", []))
        elements_match_enforced = []
        for match in elements_match_raw:
            eid = match.get("existing_element_id")
            sim = elem_sim_by_id.get(eid, 0.0)
            if sim < _ELEMENT_FLOOR:
                # Demote to create_new — similarity too low to trust coherence override
                elements_create_raw.append({
                    "chain_step": match.get("chain_step", 1),
                    "name": researched_element.get("name", ""),
                    "category": researched_element.get("category", ""),
                    "description": researched_element.get("description", ""),
                    "_floor_demoted": True,
                })
            else:
                elements_match_enforced.append(match)

        return IntegratorOutput(
            nodes_match=nodes.get("match_existing", []),
            nodes_create=nodes.get("create_new", []),
            elements_match=elements_match_enforced,
            elements_create=elements_create_raw,
            node_elements=data.get("node_elements", data.get("song_elements", [])),
            lineage_edges=data.get("lineage_edges", []),
            confidence=data.get("confidence", "low"),
            notes=data.get("notes", ""),
            raw_json=data,
            llm=result,
        )
