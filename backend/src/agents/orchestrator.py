"""Pipeline Orchestrator — no LLM, plain Python coordination.

Coordinates all five agents in sequence for a single song submission:
  Decomposer → Researcher (parallel) → Validator (parallel)
  → Integrator → Editor → apply or queue for human review

Each agent result is stored in the submissions table. Cost is tracked
cumulatively; if MAX_COST_PER_SUBMISSION_USD is exceeded the run aborts.

The Editor runs per element chain. Diffs for approved elements are applied
immediately. Diffs that need review are saved to output/diffs/.

See docs/agent-specs.md → Orchestrator section and CLAUDE.md for the
phase 7 goals.
"""

from __future__ import annotations

import json
import re
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import text

from src.agents.decomposer import ElementDecomposer
from src.agents.editor import DiffEditor
from src.agents.integrator import GraphIntegrator, fetch_candidates, merge_verifications
from src.agents.researcher import GeminiLineageResearcher, LineageResearcher
from src.agents.validator import AnthropicSourceValidator, SourceValidator
from src.config import settings
from src.db.session import SessionLocal

OUTPUT_DIR = Path(__file__).resolve().parents[3] / "output" / "diffs"

_VALID_SOURCE_TYPES = {
    "interview", "academic", "journalism", "documentary",
    "liner_notes", "wikipedia", "fan_wiki", "forum", "video", "other",
}
_VALIDATOR_STATUS_MAP = {
    "quote_mismatch": "partial",
    "claim_not_supported": "partial",
    "unreliable_source": "partial",
    "paywall_or_blocked": "paywalled",
}
_VALID_VALIDATOR_STATUSES = {
    "unverified", "verified", "partial", "claim_not_found", "url_dead", "paywalled",
}
_VALID_EDGE_TYPES = {
    "sampled", "interpolated", "covered", "technique_descent",
    "influenced_by", "first_used_on", "popularized_by",
    "stylistic_homage", "parallel_evolution",
    # backward compat aliases:
    "direct_sample", "instrument_use", "cover",
}
_VALID_CONFIDENCES = {"low", "medium", "high", "contextual"}


def _chain_fully_verified(validated_chain: list[dict[str, Any]]) -> bool:
    """Return True if every source on steps ≥ 2 is verified with claim supported.

    Used to auto-approve without calling the Editor — saves ~$0.02/element.
    """
    steps_with_sources = [s for s in validated_chain if s.get("step", 0) >= 2]
    if not steps_with_sources:
        return False
    for step in steps_with_sources:
        sources = step.get("sources", [])
        if not sources:
            return False
        for src in sources:
            if src.get("validator_status") != "verified" or not src.get("claim_supported"):
                return False
    return True


# ── result types ──────────────────────────────────────────────────────────────

@dataclass
class ElementResult:
    element: dict[str, Any]
    researcher_output: dict[str, Any]
    validator_output: dict[str, Any]
    validated_chain: list[dict[str, Any]]
    diff: dict[str, Any]
    verdict: str  # approve | needs_review | reject
    approve_for_auto_apply: bool
    issues: list[dict[str, Any]]
    applied: bool = False
    diff_path: str | None = None
    error: str | None = None


@dataclass
class PipelineResult:
    submission_id: int
    status: str  # applied | awaiting_human | partial | failed
    elements: list[ElementResult] = field(default_factory=list)
    total_cost_usd: float = 0.0
    cost_by_agent: dict[str, float] = field(default_factory=dict)
    grounding_requests_total: int = 0  # Gemini Google Search grounding calls (free ≤1500/day)
    error: str | None = None
    failed_stage: str | None = None


class CostCapExceeded(Exception):
    pass


# ── helpers ───────────────────────────────────────────────────────────────────

def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    return re.sub(r"-+", "-", text).strip("-")[:80] or "unknown"


def _unique_slug(session, table: str, base: str) -> str:
    slug = base
    for i in range(2, 200):
        exists = session.execute(
            text(f"SELECT 1 FROM {table} WHERE slug = :slug"), {"slug": slug}
        ).first()
        if exists is None:
            return slug
        slug = f"{base}-{i}"
    raise RuntimeError(f"Could not generate unique slug for {table}/{base}")


def _map_source_type(raw: str | None) -> str:
    return raw if raw in _VALID_SOURCE_TYPES else "other"


def _map_validator_status(raw: str | None) -> str:
    if not raw:
        return "unverified"
    if raw in _VALID_VALIDATOR_STATUSES:
        return raw
    return _VALIDATOR_STATUS_MAP.get(raw, "unverified")


def _map_edge_type(raw: str | None) -> str:
    # Map old names to new
    if raw == "direct_sample":
        return "sampled"
    if raw == "instrument_use":
        return "technique_descent"
    if raw == "cover":
        return "covered"
    return raw if raw in _VALID_EDGE_TYPES else "technique_descent"


def _map_confidence(raw: str | None) -> str:
    return raw if raw in _VALID_CONFIDENCES else "medium"


# ── diff application ──────────────────────────────────────────────────────────

def apply_diff(
    submission_id: int,
    diff: dict[str, Any],
    known_node_ids: dict[str, int] | None = None,
) -> dict[str, int]:
    """Apply one element's Integrator diff to the DB in a single transaction.

    Resolves all chain_step refs to real DB IDs, inserts new entities, and
    creates lineage edges with sources. Rolls back on any failure.

    `known_node_ids` is a {title_artist_key → node_id} map from previous
    elements in the same submission. When a create_new step matches a
    known key, we reuse the existing node instead of creating a duplicate.

    Returns a {title_artist_key → node_id} map of all nodes (matched and
    created) so callers can accumulate across elements.

    Backward compatible: accepts both 'nodes'/'songs' and
    'node_elements'/'song_elements' keys.
    """
    known_node_ids = known_node_ids or {}
    from src.services.youtube import fetch_youtube_url

    # Backward compat: accept both 'nodes' and 'songs'
    nodes_diff = diff.get("nodes", diff.get("songs", {}))
    elems_diff = diff.get("elements", {})

    result_node_ids: dict[str, int] = dict(known_node_ids)

    with SessionLocal() as session:
        try:
            # ── nodes ─────────────────────────────────────────────────────
            node_map: dict[int, int] = {}  # chain_step → node DB id

            for m in nodes_diff.get("match_existing", []):
                nid = m.get("existing_node_id", m.get("existing_song_id"))
                node_map[m["chain_step"]] = nid
                # Track by title+artist for dedup across elements
                title = m.get("title", "")
                artist = m.get("artist", "")
                key = f"{title}||{artist}".lower()
                if key not in result_node_ids:
                    result_node_ids[key] = nid

            for c in nodes_diff.get("create_new", []):
                kind = c.get("kind", "song")
                title = c.get("title", "")
                artist = c.get("artist", "")
                key = f"{title}||{artist}".lower()

                # Reuse node from a previous element's diff in this submission
                if key in known_node_ids:
                    node_map[c["chain_step"]] = known_node_ids[key]
                    continue

                # Slug: for artists/instruments use title only, for songs use artist-title
                if kind in ("artist", "instrument"):
                    base = _slugify(title or "unknown")
                else:
                    base = _slugify(f"{artist or 'unknown'}-{title or 'unknown'}")
                slug = _unique_slug(session, "nodes", base)

                metadata = c.get("metadata")
                metadata_json = json.dumps(metadata) if metadata else None

                node_id = session.execute(text("""
                    INSERT INTO nodes (slug, title, artist, year, kind, description, metadata)
                    VALUES (:slug, :title, :artist, :year, :kind, :description, :metadata)
                    RETURNING id
                """), {
                    "slug": slug,
                    "title": c.get("title", ""),
                    "artist": c.get("artist"),
                    "year": c.get("year"),
                    "kind": kind,
                    "description": c.get("description"),
                    "metadata": metadata_json,
                }).scalar_one()
                node_map[c["chain_step"]] = node_id
                result_node_ids[key] = node_id

                # Auto-populate media_url for new song nodes
                if kind == "song" and not c.get("media_url"):
                    try:
                        url = fetch_youtube_url(
                            c.get("title", ""), c.get("artist"), c.get("year")
                        )
                        session.execute(
                            text("UPDATE nodes SET media_url = :url WHERE id = :id"),
                            {"url": url, "id": node_id},
                        )
                    except Exception:
                        pass  # Never block the diff on YouTube failure

            # ── elements ──────────────────────────────────────────────────
            elem_map: dict[int, int] = {}  # chain_step → element DB id

            for m in elems_diff.get("match_existing", []):
                elem_map[m["chain_step"]] = m["existing_element_id"]

            for c in elems_diff.get("create_new", []):
                slug = _unique_slug(
                    session, "elements",
                    _slugify(c.get("name", "unknown"))
                )
                elem_id = session.execute(text("""
                    INSERT INTO elements (slug, name, category, description)
                    VALUES (:slug, :name, :category, :description)
                    RETURNING id
                """), {
                    "slug": slug,
                    "name": c.get("name", ""),
                    "category": c.get("category", "production"),
                    "description": c.get("description"),
                }).scalar_one()
                elem_map[c["chain_step"]] = elem_id

            # Fallback element ID for edge refs that have no explicit mapping.
            primary_elem_id = next(iter(elem_map.values())) if elem_map else None

            # ── node_elements ─────────────────────────────────────────────
            # Also build node_step → element_id for edge resolution.
            node_step_to_elem: dict[int, int] = {}

            # Backward compat: accept both keys
            ne_list = diff.get("node_elements", diff.get("song_elements", []))
            for ne in ne_list:
                node_step = ne.get("song_ref", ne.get("node_ref", {})).get("chain_step")
                elem_step = ne.get("element_ref", {}).get("chain_step")
                node_id = node_map.get(node_step)
                elem_id = elem_map.get(elem_step)
                if node_id is None or elem_id is None:
                    continue
                session.execute(text("""
                    INSERT INTO node_elements (node_id, element_id, role)
                    VALUES (:node_id, :element_id, :role)
                    ON CONFLICT (node_id, element_id) DO NOTHING
                """), {"node_id": node_id, "element_id": elem_id, "role": ne.get("role")})
                node_step_to_elem.setdefault(node_step, elem_id)

            # ── lineage_edges + edge_sources ──────────────────────────────
            for edge in diff.get("lineage_edges", []):
                from_step = edge.get("from_ref", {}).get("chain_step")
                to_step = edge.get("to_ref", {}).get("chain_step")

                from_node_id = node_map.get(from_step)
                to_node_id = node_map.get(to_step)
                if from_node_id is None or to_node_id is None:
                    raise ValueError(
                        f"Unresolvable node ref in lineage edge: "
                        f"from_step={from_step} to_step={to_step}. "
                        f"node_map keys={list(node_map)}"
                    )

                # Element refs are nullable for non-song edges (e.g. influenced_by)
                from_elem_id = node_step_to_elem.get(from_step, primary_elem_id)
                to_elem_id = node_step_to_elem.get(to_step, primary_elem_id)
                # For certain edge types, element refs don't apply
                edge_type = _map_edge_type(edge.get("edge_type"))
                if edge_type in ("influenced_by", "first_used_on", "popularized_by"):
                    from_elem_id = None
                    to_elem_id = None

                edge_id = session.execute(text("""
                    INSERT INTO lineage_edges
                        (from_node_id, from_element_id, to_node_id, to_element_id,
                         edge_type, confidence, is_contested, rationale, submission_id)
                    VALUES
                        (:from_node_id, :from_element_id, :to_node_id, :to_element_id,
                         :edge_type, :confidence, :is_contested, :rationale, :submission_id)
                    RETURNING id
                """), {
                    "from_node_id": from_node_id,
                    "from_element_id": from_elem_id,
                    "to_node_id": to_node_id,
                    "to_element_id": to_elem_id,
                    "edge_type": edge_type,
                    "confidence": _map_confidence(edge.get("confidence")),
                    "is_contested": bool(edge.get("is_contested", False)),
                    "rationale": edge.get("rationale"),
                    "submission_id": submission_id,
                }).scalar_one()

                for src in edge.get("sources", []):
                    session.execute(text("""
                        INSERT INTO edge_sources
                            (edge_id, url, source_type, quote, author,
                             published_year, validator_status, validator_notes)
                        VALUES
                            (:edge_id, :url, :source_type, :quote, :author,
                             :published_year, :validator_status, :validator_notes)
                    """), {
                        "edge_id": edge_id,
                        "url": src.get("url", ""),
                        "source_type": _map_source_type(src.get("source_type")),
                        "quote": src.get("quote"),
                        "author": src.get("author"),
                        "published_year": src.get("published_year"),
                        "validator_status": _map_validator_status(src.get("validator_status")),
                        "validator_notes": src.get("validator_notes"),
                    })

            session.commit()
            return result_node_ids

        except Exception:
            session.rollback()
            raise


# ── DB helpers ────────────────────────────────────────────────────────────────

def _db_create_submission(title: str, artist: str, year: int | None) -> int:
    with SessionLocal() as session:
        row = session.execute(text("""
            INSERT INTO submissions (song_title, song_artist, song_year_hint, status, started_at)
            VALUES (:title, :artist, :year, 'queued', now())
            RETURNING id
        """), {"title": title, "artist": artist, "year": year}).scalar_one()
        session.commit()
        return row


def _db_update_status(submission_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.execute(text("""
            UPDATE submissions SET status = :status WHERE id = :id
        """), {"status": status, "id": submission_id})
        session.commit()


def _db_store_results(
    submission_id: int,
    *,
    decomposer_output: dict | None = None,
    researcher_output: list | None = None,
    validator_output: list | None = None,
    integrator_diff: list | None = None,
    editor_verdict: list | None = None,
    research_context: list | None = None,
    cost_usd_total: float = 0.0,
    cost_usd_by_agent: dict | None = None,
    status: str | None = None,
    error_message: str | None = None,
    failed_stage: str | None = None,
) -> None:
    fields: list[str] = []
    params: dict[str, Any] = {"id": submission_id}

    if decomposer_output is not None:
        fields.append("decomposer_output = :decomposer_output")
        params["decomposer_output"] = json.dumps(decomposer_output)
    if researcher_output is not None:
        fields.append("researcher_output = :researcher_output")
        params["researcher_output"] = json.dumps(researcher_output)
    if validator_output is not None:
        fields.append("validator_output = :validator_output")
        params["validator_output"] = json.dumps(validator_output)
    if integrator_diff is not None:
        fields.append("integrator_diff = :integrator_diff")
        params["integrator_diff"] = json.dumps(integrator_diff)
    if editor_verdict is not None:
        fields.append("editor_verdict = :editor_verdict")
        params["editor_verdict"] = json.dumps(editor_verdict)
    if research_context is not None:
        fields.append("research_context = :research_context")
        params["research_context"] = json.dumps(research_context)
    if cost_usd_total:
        fields.append("cost_usd_total = :cost_usd_total")
        params["cost_usd_total"] = cost_usd_total
    if cost_usd_by_agent is not None:
        fields.append("cost_usd_by_agent = :cost_usd_by_agent")
        params["cost_usd_by_agent"] = json.dumps(cost_usd_by_agent)
    if status is not None:
        fields.append("status = :status")
        params["status"] = status
    if error_message is not None:
        fields.append("error_message = :error_message")
        params["error_message"] = error_message
    if failed_stage is not None:
        fields.append("failed_stage = :failed_stage")
        params["failed_stage"] = failed_stage

    if not fields:
        return

    fields.append("completed_at = now()")
    with SessionLocal() as session:
        session.execute(
            text(f"UPDATE submissions SET {', '.join(fields)} WHERE id = :id"),
            params,
        )
        session.commit()


def _db_log_agent_run(
    submission_id: int,
    agent_name: str,
    model: str,
    result,
    input_summary: str = "",
    error: str | None = None,
) -> None:
    with SessionLocal() as session:
        session.execute(text("""
            INSERT INTO agent_runs
                (submission_id, agent_name, model, input_summary,
                 prompt_tokens, completion_tokens, cost_usd, duration_ms, error, completed_at)
            VALUES
                (:submission_id, :agent_name, :model, :input_summary,
                 :prompt_tokens, :completion_tokens, :cost_usd, :duration_ms, :error, now())
        """), {
            "submission_id": submission_id,
            "agent_name": agent_name,
            "model": result.model if result else model,
            "input_summary": input_summary,
            "prompt_tokens": result.input_tokens if result else None,
            "completion_tokens": result.output_tokens if result else None,
            "cost_usd": result.cost_usd if result else None,
            "duration_ms": result.duration_ms if result else None,
            "error": error,
        })
        session.commit()


# ── orchestrator ──────────────────────────────────────────────────────────────

Progress = Callable[[str, str], None]  # (stage, message)


def _build_retry_hints(
    step_failures: dict[int, list[dict]],
    chain: list[dict],
    vout: Any,
) -> list[str]:
    """Build diagnostic retry hints from validator failure data.

    Instead of generic "search for alternative source" hints, this tells the
    Researcher exactly what went wrong: dead URLs to avoid, paywalled sites,
    claims that weren't supported, and quotes that weren't found.
    """
    hints: list[str] = []

    # Chain-level context from the Validator
    chain_assessment = getattr(vout, "chain_assessment", {}) or {}
    weakest_reason = chain_assessment.get("weakest_step_reason", "")
    if weakest_reason:
        hints.append(f"PREVIOUS ATTEMPT FAILED. Validator assessment: {weakest_reason}")
    if vout.notes:
        hints.append(f"Validator notes: {vout.notes[:300]}")

    for step_num, failures in sorted((k, v) for k, v in step_failures.items() if k is not None):
        step_data = next(
            (s for s in chain if s.get("step") == step_num), {}
        )
        song_title = step_data.get("node_title", step_data.get("song_title", f"step {step_num}"))
        edge_type = step_data.get("edge_type", "unknown")

        # Categorize failures for this step
        dead_urls: list[str] = []
        paywalled_urls: list[str] = []
        claim_failures: list[str] = []
        quote_mismatches: list[str] = []

        for v in failures:
            status = v.get("validator_status", "")
            url = v.get("url", "unknown")
            notes = v.get("validator_notes", "")

            if status == "url_dead":
                dead_urls.append(url)
            elif status == "paywall_or_blocked":
                paywalled_urls.append(url)
            elif status in ("claim_not_found", "claim_not_supported"):
                detail = f"{url} — {notes}" if notes else url
                claim_failures.append(detail)
            elif status == "quote_mismatch":
                detail = f"{url} — {notes}" if notes else url
                quote_mismatches.append(detail)
            else:
                detail = f"{url} ({status}) — {notes}" if notes else url
                claim_failures.append(detail)

        # Build structured hint for this step
        parts = [f"Step {step_num} ({song_title}, edge_type={edge_type}): RETRY NEEDED."]

        if dead_urls:
            parts.append(
                f"  DEAD URLs (do NOT retry these): {', '.join(dead_urls[:3])}"
            )
        if paywalled_urls:
            parts.append(
                f"  PAYWALLED (do NOT retry these sites): {', '.join(paywalled_urls[:3])}"
            )
        if claim_failures:
            parts.append(
                "  CLAIM NOT SUPPORTED (source exists but does not support the edge): "
                + "; ".join(claim_failures[:2])
            )
        if quote_mismatches:
            parts.append(
                "  QUOTE NOT FOUND on page: " + "; ".join(quote_mismatches[:2])
            )

        # Actionable guidance based on failure type
        if claim_failures and not dead_urls and not paywalled_urls:
            parts.append(
                "  ACTION: The source exists but doesn't support this specific connection. "
                "Consider: (1) using the two-source genealogy model (one source for origin, "
                "one for presence), (2) whether this intermediate step is valid, or "
                "(3) finding a different source with explicit directional language."
            )
        elif dead_urls or paywalled_urls:
            parts.append(
                "  ACTION: Find alternative FREE sources. Try: Wikipedia, Genius, "
                "Sound on Sound, Red Bull Music Academy, NPR Music, The Guardian."
            )
        elif quote_mismatches:
            parts.append(
                "  ACTION: The quote you cited is not on the page. Re-fetch and copy "
                "the EXACT text, or find a different source entirely."
            )

        hints.append("\n".join(parts))

    return hints


class Orchestrator:
    def __init__(
        self,
        cost_cap_usd: float | None = None,
        max_parallel: int = 3,
        researcher=None,
        validator=None,
    ) -> None:
        """Coordinate the full pipeline.

        Default pair: GeminiLineageResearcher + SourceValidator (Gemini).
        Pass `researcher=LineageResearcher()` and `validator=AnthropicSourceValidator()`
        for the original Claude Sonnet researcher + Gemini validator pair.
        """
        self._cost_cap = cost_cap_usd or settings.max_cost_per_submission_usd
        self._max_parallel = max_parallel
        self._decomposer = ElementDecomposer()
        self._researcher = researcher if researcher is not None else GeminiLineageResearcher()
        self._validator = validator if validator is not None else SourceValidator()
        self._integrator = GraphIntegrator()
        self._editor = DiffEditor()

    def run(
        self,
        song_title: str,
        song_artist: str,
        song_year: int | None = None,
        max_elements: int | None = None,
        extra_context: str | None = None,
        on_progress: Progress | None = None,
        verbose: bool = False,
    ) -> PipelineResult:
        """Run the full pipeline for a song. Returns a PipelineResult."""
        log = on_progress or (lambda stage, msg: None)
        total_cost = 0.0
        cost_by: dict[str, float] = {}
        total_grounding = 0
        sub_id = _db_create_submission(song_title, song_artist, song_year)

        def _add_cost(agent: str, amount: float, grounding: int = 0) -> None:
            nonlocal total_cost, total_grounding
            cost_by[agent] = cost_by.get(agent, 0.0) + amount
            total_cost += amount
            total_grounding += grounding
            if total_cost > self._cost_cap:
                raise CostCapExceeded(
                    f"Cost cap ${self._cost_cap:.2f} exceeded "
                    f"(spent ${total_cost:.4f} through {agent})"
                )

        try:
            # ── 1. Decompose ───────────────────────────────────────────────
            _db_update_status(sub_id, "decomposing")
            log("decomposing", f"decomposing {song_title} by {song_artist}")
            decomp = self._decomposer.decompose(
                song_title=song_title,
                song_artist=song_artist,
                song_year_hint=song_year,
                extra_context=extra_context,
            )
            _add_cost("decomposer", decomp.llm.cost_usd)
            if decomp.prefetch_llm:
                _add_cost("decomposer", decomp.prefetch_llm.cost_usd)
            _db_log_agent_run(sub_id, "decomposer", decomp.llm.model, decomp.llm,
                              f"{song_title} / {song_artist}")
            _db_store_results(sub_id, decomposer_output=decomp.raw_json)
            log("decomposing", f"found {len(decomp.elements)} elements")
            for i, el in enumerate(decomp.elements, 1):
                name = el.get("name", "?")
                cat = el.get("category", "?")
                role = el.get("role", "?")
                log("decomposing", f"  [{i}] [{cat}] {name} (role={role})")
                if verbose:
                    desc = el.get("description", "")
                    if desc:
                        log("decomposing", f"      {desc[:150]}")
            if decomp.notes:
                log("decomposing", f"  notes: {decomp.notes}")

            elements = decomp.elements
            if max_elements:
                elements = elements[:max_elements]
            if not elements:
                reason = decomp.notes or "song unknown — try --extra-context with a description"
                raise ValueError(f"Decomposer returned no elements: {reason}")

            song_context = {
                "title": decomp.song.get("title", song_title),
                "artist": decomp.song.get("artist", song_artist),
                "year": decomp.song.get("year", song_year),
                "album": decomp.song.get("album"),
            }

            # ── 2. Research (parallel) ────────────────────────────────────
            _db_update_status(sub_id, "researching")
            log("researching", f"running Researcher for {len(elements)} elements")

            researcher_results: dict[int, Any] = {}
            researcher_errors: dict[int, str] = {}

            def _research(idx: int, elem: dict) -> tuple[int, Any]:
                return idx, self._researcher.research(
                    element={"name": elem["name"], "category": elem.get("category", ""),
                              "description": elem.get("description", "")},
                    song_context=song_context,
                )

            with ThreadPoolExecutor(max_workers=self._max_parallel) as pool:
                futs = {pool.submit(_research, i, e): i for i, e in enumerate(elements)}
                for fut in as_completed(futs):
                    try:
                        idx, rout = fut.result()
                        researcher_results[idx] = rout
                        _add_cost("researcher", rout.llm.cost_usd, rout.llm.grounding_requests)
                        _db_log_agent_run(sub_id, "researcher", rout.llm.model, rout.llm,
                                          elements[idx]["name"])
                        grounding_note = (
                            f", {rout.llm.grounding_requests} searches"
                            if rout.llm.grounding_requests else ""
                        )
                        log("researching", f"  [{idx+1}/{len(elements)}] {elements[idx]['name']}: "
                            f"{len(rout.chain)} steps, ${rout.llm.cost_usd:.4f}{grounding_note}")
                        if verbose:
                            chain_str = " -> ".join(
                                f"{s.get('node_title', s.get('song_title','?'))} "
                                f"({s.get('node_year', s.get('song_year','?'))})"
                                for s in rout.chain
                            )
                            log("researching", f"    chain: {chain_str}")
                            log("researching",
                                f"    confidence: [bold]{rout.confidence}[/bold]"
                                f" | terminates_at_origin: {rout.terminates_at_origin}")
                            if rout.notes:
                                log("researching", f"    notes: {rout.notes[:300]}")
                            # Show sources found per step
                            for step in rout.chain[1:]:  # skip anchor
                                step_num = step.get("step", "?")
                                edge = step.get("edge_type", "?")
                                n_src = len(step.get("sources", []))
                                rationale = (step.get("rationale") or "")[:150]
                                log("researching",
                                    f"    step {step_num} ({edge}): {n_src} source(s) — {rationale}")
                            # Show interpretive lineage if any
                            if rout.interpretive_lineage:
                                log("researching", f"    [dim]interpretive_lineage ({len(rout.interpretive_lineage)} items):[/dim]")
                                for il in rout.interpretive_lineage[:5]:
                                    title = il.get("node_title", il.get("song_title", "?"))
                                    artist = il.get("node_artist", il.get("song_artist", "?"))
                                    year = il.get("node_year", il.get("song_year", "?"))
                                    claim = (il.get("claim") or il.get("relationship") or "")[:100]
                                    tier = il.get("evidence_tier", "?")
                                    log("researching", f"      · {title} ({artist}, {year}) [{tier}]: {claim}")
                            # Show evidence gaps
                            if rout.evidence_gaps:
                                for eg in rout.evidence_gaps[:3]:
                                    log("researching", f"    [yellow]gap:[/yellow] {eg.get('gap', '')[:150]}")
                            # Show searched queries
                            if rout.searched_queries:
                                log("researching", f"    [dim]queries: {', '.join(rout.searched_queries[:6])}[/dim]")
                    except Exception as exc:
                        researcher_errors[futs[fut]] = str(exc)
                        log("researching", f"  [{futs[fut]+1}] failed: {exc}")

            r_outputs = [
                (elements[i], researcher_results[i].raw_json)
                for i in sorted(researcher_results)
            ]
            _db_store_results(sub_id, researcher_output=[
                {"element": e["name"], "chain": r.get("chain", [])}
                for e, r in r_outputs
            ])

            # Persist interpretive lineage and evidence gaps (survives even if chain is rejected)
            research_ctx = []
            for e, r in r_outputs:
                ctx_entry: dict[str, Any] = {"element": e["name"]}
                if r.get("interpretive_lineage"):
                    ctx_entry["interpretive_lineage"] = r["interpretive_lineage"]
                if r.get("evidence_gaps"):
                    ctx_entry["evidence_gaps"] = r["evidence_gaps"]
                if r.get("searched_queries"):
                    ctx_entry["searched_queries"] = r["searched_queries"]
                if len(ctx_entry) > 1:  # has more than just the element name
                    research_ctx.append(ctx_entry)
            if research_ctx:
                _db_store_results(sub_id, research_context=research_ctx)

            # ── 3. Validate (parallel) ────────────────────────────────────
            _db_update_status(sub_id, "validating")
            log("validating", f"running Validator for {len(r_outputs)} chains")

            validator_results: dict[int, Any] = {}

            def _validate(idx: int, r_out: dict) -> tuple[int, Any]:
                return idx, self._validator.validate(researcher_output=r_out)

            with ThreadPoolExecutor(max_workers=self._max_parallel) as pool:
                futs = {pool.submit(_validate, i, r): i for i, (_, r) in enumerate(r_outputs)}
                for fut in as_completed(futs):
                    try:
                        idx, vout = fut.result()
                        validator_results[idx] = vout
                        _add_cost("validator", vout.llm.cost_usd)
                        _db_log_agent_run(sub_id, "validator", vout.llm.model, vout.llm,
                                          r_outputs[idx][0]["name"])
                        log("validating", f"  [{idx+1}/{len(r_outputs)}] "
                            f"{r_outputs[idx][0]['name']}: {vout.overall}, ${vout.llm.cost_usd:.4f}")
                        if verbose:
                            STATUS_COLOR_MAP = {
                                "verified": "green", "paywalled": "yellow",
                                "claim_not_found": "red", "url_dead": "red",
                                "partial": "yellow", "unverified": "dim",
                                "paywall_or_blocked": "yellow", "quote_mismatch": "red",
                                "unreliable_source": "yellow",
                            }
                            for vstep in vout.verifications:
                                step_num = vstep.get("chain_step", "?")
                                for src in vstep.get("sources", []):
                                    status = src.get("validator_status", "unverified")
                                    sc = STATUS_COLOR_MAP.get(status, "white")
                                    pub = (src.get("publication") or src.get("url", ""))[:35]
                                    note = (src.get("validator_notes") or "")[:200]
                                    claimed = "[green]claim_ok[/green]" if src.get("claim_supported") else "[red]claim_fail[/red]"
                                    fetched = "fetched" if src.get("fetched_ok") else "[red]fetch_fail[/red]"
                                    log("validating",
                                        f"    step {step_num} · {pub}: "
                                        f"[{sc}]{status}[/{sc}] | {claimed} | {fetched}"
                                        + (f"\n{'':>16}  → {note}" if note else ""))
                            # Show chain assessment
                            ca = vout.chain_assessment
                            if ca:
                                weakest = ca.get("weakest_step", "?")
                                reason = ca.get("weakest_step_reason", "")
                                missing = ca.get("missing_evidence_steps", [])
                                log("validating",
                                    f"    [bold]assessment:[/bold] overall={vout.overall} | "
                                    f"weakest_step={weakest} | missing_evidence={missing}")
                                if reason:
                                    log("validating", f"    weakest_reason: {reason[:200]}")
                            if vout.notes:
                                log("validating", f"    overall notes: {vout.notes[:300]}")
                    except Exception as exc:
                        log("validating", f"  [{futs[fut]+1}] failed: {exc}")

            # ── 3b. Retry elements with unverifiable sources ──────────────
            # verifications is a flat list — one entry per source, with chain_step
            # and source_index fields (not a nested {chain_step, sources:[]} structure).
            _OVERALL_RANK = {"verified": 3, "partial": 2, "weak": 1, "contested": 1, "unverified": 0, "rejected": -1}

            for i, (elem, r_out) in enumerate(r_outputs):
                if i not in validator_results or validator_results[i].overall == "verified":
                    continue
                vout = validator_results[i]
                chain = r_out.get("chain", [])

                # Group failed verifications by chain_step.
                # Trigger on: dead URL, quote not found, or quote present but
                # claim not directionally supported (partial + claim_supported=false).
                step_failures: dict[int, list[dict]] = {}
                for v in vout.verifications:
                    # Trigger retry whenever a source does not support its claim,
                    # regardless of the specific status. Raw Validator statuses
                    # include "quote_mismatch" (quote absent from page) which the
                    # Integrator later maps to "claim_not_found" — checking only
                    # "claim_not_found" here would miss those failures entirely.
                    if not v.get("claim_supported", True):
                        step_num = v.get("chain_step", 0)
                        step_failures.setdefault(step_num, []).append(v)

                if not step_failures:
                    continue

                hints = _build_retry_hints(step_failures, chain, vout)

                log("validating",
                    f"  [{i+1}] retrying {elem['name']} "
                    f"({len(step_failures)} step(s) with failed sources)")
                try:
                    retry_rout = self._researcher.research(
                        element={"name": elem["name"], "category": elem.get("category", ""),
                                 "description": elem.get("description", "")},
                        song_context=song_context,
                        known_origin_hints=hints,
                    )
                    _add_cost("researcher_retry", retry_rout.llm.cost_usd,
                              retry_rout.llm.grounding_requests)
                    _db_log_agent_run(sub_id, "researcher_retry", retry_rout.llm.model,
                                      retry_rout.llm, elem["name"])

                    retry_vout = self._validator.validate(researcher_output=retry_rout.raw_json)
                    _add_cost("validator_retry", retry_vout.llm.cost_usd)
                    _db_log_agent_run(sub_id, "validator_retry", retry_vout.llm.model,
                                      retry_vout.llm, elem["name"])

                    if (_OVERALL_RANK.get(retry_vout.overall, 0)
                            > _OVERALL_RANK.get(vout.overall, 0)):
                        log("validating",
                            f"    retry improved: {vout.overall} → {retry_vout.overall}")
                        r_outputs[i] = (elem, retry_rout.raw_json)
                        validator_results[i] = retry_vout
                    else:
                        log("validating", f"    retry did not improve: kept {vout.overall}")
                except CostCapExceeded:
                    log("validating", f"  [{i+1}] retry skipped — cost cap reached")
                except Exception as exc:
                    log("validating", f"  [{i+1}] retry failed for {elem['name']}: {exc}")

            _db_store_results(sub_id, validator_output=[
                {"element": r_outputs[i][0]["name"], "overall": validator_results[i].overall}
                for i in sorted(validator_results)
            ])

            # ── 4. Integrate each chain ───────────────────────────────────
            _db_update_status(sub_id, "integrating")
            log("integrating", "running Integrator for each chain")

            element_results: list[ElementResult] = []
            all_diffs = []

            for i in sorted(validator_results):
                elem, r_out = r_outputs[i]
                vout = validator_results[i]

                chain = r_out.get("chain", [])
                validated_chain = merge_verifications(chain, vout.verifications)

                try:
                    db_candidates = fetch_candidates(chain, elem)
                except Exception as exc:
                    log("integrating", f"  DB candidate fetch failed for {elem['name']}: {exc}")
                    db_candidates = {
                        "nodes": [{"candidate_for_step": s.get("step"), "matches": []} for s in chain],
                        "elements": [{"candidate_for_step": 1, "matches": []}],
                    }

                iout = self._integrator.integrate(
                    validated_chain=validated_chain,
                    db_candidates=db_candidates,
                    researched_element=elem,
                    is_contested=r_out.get("is_contested", False),
                    researcher_notes=r_out.get("notes", ""),
                )
                _add_cost("integrator", iout.llm.cost_usd)
                _db_log_agent_run(sub_id, "integrator", iout.llm.model, iout.llm, elem["name"])
                all_diffs.append({"element": elem["name"], "diff": iout.raw_json})
                log("integrating", f"  {elem['name']}: confidence={iout.confidence}, "
                    f"${iout.llm.cost_usd:.4f}")
                if verbose:
                    nodes_d = iout.raw_json.get("nodes", iout.raw_json.get("songs", {}))
                    for m in nodes_d.get("match_existing", []):
                        log("integrating",
                            f"    step {m['chain_step']} node: [green]matched[/green] "
                            f"existing id={m.get('existing_node_id', m.get('existing_song_id'))} "
                            f"({m.get('match_confidence','?')})")
                    for c in nodes_d.get("create_new", []):
                        log("integrating",
                            f"    step {c['chain_step']} node: [yellow]create new[/yellow] "
                            f"\"{c.get('title','?')}\" by {c.get('artist','?')} ({c.get('year','?')}) "
                            f"<{c.get('kind', 'song')}>")
                    elems_d = iout.raw_json.get("elements", {})
                    for m in elems_d.get("match_existing", []):
                        log("integrating",
                            f"    element: [green]matched[/green] existing id={m['existing_element_id']} "
                            f"({m.get('match_confidence','?')})")
                    for c in elems_d.get("create_new", []):
                        log("integrating",
                            f"    element: [yellow]create new[/yellow] \"{c.get('name','?')}\" "
                            f"[{c.get('category','?')}]")
                    if iout.raw_json.get("notes"):
                        log("integrating", f"    notes: {iout.raw_json['notes'][:200]}")

                element_results.append(ElementResult(
                    element=elem,
                    researcher_output=r_out,
                    validator_output=vout.raw_json,
                    validated_chain=validated_chain,
                    diff=iout.raw_json,
                    verdict="",
                    approve_for_auto_apply=False,
                    issues=[],
                ))

            _db_store_results(sub_id, integrator_diff=all_diffs)

            # ── 5. Editor — one call per element ──────────────────────────
            _db_update_status(sub_id, "reviewing")
            log("reviewing", f"running Editor for {len(element_results)} diffs")

            editor_verdicts = []
            for er in element_results:
                # Skip Editor for diffs with no lineage edges (1-step chains)
                if not er.diff.get("lineage_edges"):
                    er.verdict = "reject"
                    er.approve_for_auto_apply = False
                    er.issues = [{"severity": "high", "location": "chain",
                                  "concern": "No lineage edges — chain has only the anchor step."}]
                    editor_verdicts.append({
                        "element": er.element["name"],
                        "verdict": "reject",
                        "approve_for_auto_apply": False,
                        "issues": er.issues,
                        "summary": "Auto-rejected: zero-edge diff (no lineage to apply).",
                    })
                    log("reviewing", f"  {er.element['name']}: [dim]auto-reject (no edges)[/dim]")
                    continue

                # Skip Editor when Validator fully verified all sources
                if _chain_fully_verified(er.validated_chain):
                    er.verdict = "approve"
                    er.approve_for_auto_apply = True
                    er.issues = []
                    editor_verdicts.append({
                        "element": er.element["name"],
                        "verdict": "approve",
                        "approve_for_auto_apply": True,
                        "issues": [],
                        "summary": "Auto-approved: all sources verified by Validator.",
                    })
                    log("reviewing", f"  {er.element['name']}: [green]auto-approve (fully verified)[/green]")
                    continue

                eout = self._editor.edit(
                    diff=er.diff,
                    validated_chain=er.validated_chain,
                    decomposer_output=decomp.raw_json,
                )
                _add_cost("editor", eout.llm.cost_usd)
                _db_log_agent_run(sub_id, "editor", eout.llm.model, eout.llm,
                                  er.element["name"])
                er.verdict = eout.verdict
                er.approve_for_auto_apply = eout.approve_for_auto_apply
                er.issues = eout.issues
                editor_verdicts.append({
                    "element": er.element["name"],
                    "verdict": eout.verdict,
                    "approve_for_auto_apply": eout.approve_for_auto_apply,
                    "issues": eout.issues,
                    "summary": eout.summary,
                })
                log("reviewing", f"  {er.element['name']}: {eout.verdict}")
                if verbose:
                    SEV_COLOR = {"high": "red", "medium": "yellow", "minor": "dim"}
                    for issue in eout.issues:
                        sev = issue.get("severity", "?")
                        sc = SEV_COLOR.get(sev, "white")
                        concern = issue.get("concern", "")[:150]
                        log("reviewing", f"    [[{sc}]{sev.upper()}[/{sc}]] {concern}")
                    if eout.summary:
                        log("reviewing", f"    summary: {eout.summary[:300]}")

            _db_store_results(
                sub_id,
                editor_verdict=editor_verdicts,
                cost_usd_total=total_cost,
                cost_usd_by_agent=cost_by,
            )

            # ── 6. Apply approved diffs, save the rest ────────────────────
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            any_applied = False
            any_pending = False
            known_node_ids: dict[str, int] = {}  # accumulate across elements to prevent duplicates

            for er in element_results:
                if er.approve_for_auto_apply:
                    try:
                        known_node_ids = apply_diff(sub_id, er.diff, known_node_ids)
                        er.applied = True
                        any_applied = True
                        log("applying", f"  applied diff for {er.element['name']}")
                    except Exception as exc:
                        er.error = str(exc)
                        any_pending = True
                        log("applying", f"  apply failed for {er.element['name']}: {exc}")
                        slug = _slugify(er.element["name"])
                        path = OUTPUT_DIR / f"{sub_id}-{slug}.json"
                        path.write_text(json.dumps(er.diff, indent=2, ensure_ascii=False),
                                        encoding="utf-8")
                        er.diff_path = str(path)
                else:
                    any_pending = True
                    slug = _slugify(er.element["name"])
                    path = OUTPUT_DIR / f"{sub_id}-{slug}.json"
                    path.write_text(json.dumps(er.diff, indent=2, ensure_ascii=False),
                                    encoding="utf-8")
                    er.diff_path = str(path)
                    log("pending", f"  saved diff for {er.element['name']} -> {path.name}")

            if any_applied and not any_pending:
                final_status = "applied"
            elif any_applied and any_pending:
                final_status = "awaiting_human"  # partial apply
            elif any_pending:
                final_status = "awaiting_human"
            else:
                final_status = "failed"

            _db_store_results(sub_id, status=final_status,
                              cost_usd_total=total_cost, cost_usd_by_agent=cost_by)

            return PipelineResult(
                submission_id=sub_id,
                status=final_status,
                elements=element_results,
                total_cost_usd=total_cost,
                cost_by_agent=cost_by,
                grounding_requests_total=total_grounding,
            )

        except CostCapExceeded as exc:
            _db_store_results(sub_id, status="failed", error_message=str(exc),
                              failed_stage="cost_cap", cost_usd_total=total_cost,
                              cost_usd_by_agent=cost_by)
            return PipelineResult(sub_id, "failed", error=str(exc),
                                  failed_stage="cost_cap", total_cost_usd=total_cost)

        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            _db_store_results(sub_id, status="failed", error_message=str(exc),
                              cost_usd_total=total_cost, cost_usd_by_agent=cost_by)
            return PipelineResult(sub_id, "failed", error=msg, total_cost_usd=total_cost)
