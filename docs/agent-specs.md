# Agent Specifications

The five agents in the Music Lineage pipeline. The orchestrator is plain code (no LLM) and is documented at the bottom.

Each spec defines: the model, the input contract, the output contract (as JSON schema), the prompt's job, success criteria, and known failure modes. These contracts are what `agents/base.py` and the orchestrator rely on — change them deliberately.

**Common conventions**
- All agent outputs are JSON. Prompts must include the schema and an example.
- All agents log to `agent_runs` table with cost, tokens, duration.
- All agents return a `confidence` field (`low | medium | high`) and a `notes` field for free-form caveats.
- On parse failure, the orchestrator retries once with a "your previous output failed JSON parsing, here it is, fix it" prompt before marking the submission failed.

**Node types in the graph**
| Kind | Description | `artist` field | `year` field |
|---|---|---|---|
| `song` | A specific recording (default) | Artist/band | Release year |
| `album` | Album (when one track can't represent an innovation) | Artist/band | Release year |
| `artist` | Artist/producer (influence bridges or terminals) | null | null |
| `instrument` | Physical instrument or software | null | Invention year |

**Edge types**
| Edge type | Typical from -> to | Element refs required? |
|---|---|---|
| `sampled` | song -> song | Yes |
| `interpolated` | song -> song | Yes |
| `covered` | song -> song | Yes |
| `technique_descent` | song -> song | Yes |
| `influenced_by` | artist -> artist | No |
| `first_used_on` | instrument -> song/album | No |
| `popularized_by` | instrument -> artist | No |
| `stylistic_homage` | any -> any | Optional |
| `parallel_evolution` | any -> any | Optional |

---

## Agent 1 — Element Decomposer

**Model:** `claude-haiku-4-5` (with `claude-sonnet-4-6` fallback when no prefetch context)
**Tools:** `web_search` + `web_fetch` (prefetch step to grab Wikipedia/Genius context)
**Cost target:** ≤ $0.05 per call (including prefetch)
**Latency target:** < 20s

### Input
```json
{
  "song_title": "Believe",
  "song_artist": "Cher",
  "song_year_hint": 1998,
  "extra_context": null
}
```

### Output
```json
{
  "song": {
    "title": "Believe",
    "artist": "Cher",
    "year": 1998,
    "album": "Believe",
    "kind": "song"
  },
  "elements": [
    {
      "name": "Auto-Tune as audible vocal effect",
      "category": "production",
      "description": "Pitch correction set to extreme retune speed, producing the characteristic snap-to-pitch artifact rather than transparent correction.",
      "role": "central"
    }
  ],
  "confidence": "high",
  "notes": "Year confirmed via well-known release date."
}
```

### Prompt's job
1. Identify 1–6 elements that *characterize* this song. Not "drums" — "syncopated 808 kick on the 'and' of 2." Specificity is the whole game. Fewer strong elements beats more weak ones.
2. Categorize each into one of: `rhythm, melody, harmony, timbre, production, vocal, arrangement, lyric_motif, instrument, sample`.
3. Mark `role` as `central` (defines the song) or `feature` (notable but not defining) or `background`.
4. Refuse to invent elements: if you don't know the song, say so in `notes` and return `confidence: "low"`.
5. Pre-fetches Wikipedia/Genius context to ground factual claims (samples, gear credits). Filters out session musician credits.

### Success criteria
- ≥70% of returned elements would also appear in a domain expert's manual decomposition (measured against seed corpus).
- No element name is generic enough that a researcher couldn't write a search query for it.
- Categories are correct.

### Known failure modes
- **Generic elements** ("vocals", "synth lead") — caught by specificity_score, but watch for the model gaming it by adding adjectives without substance.
- **Hallucinated songs** — for unknown songs the model invents elements. Mitigate with the explicit refusal instruction + low-confidence flagging.
- **Era-anachronism** — assigning modern production techniques to old songs.

---

## Agent 2 — Lineage Researcher

**Model:** `gemini-2.5-pro` (default) or `claude-sonnet-4-6` (with `--sonnet-researcher`)
**Tools:** Google Search grounding + `url_context` (Gemini default) or Anthropic `web_search` + `web_fetch` (Sonnet)
**Cost target:** $0.10–0.30 per element (one researcher call per element)
**Latency target:** < 90s

### Input
```json
{
  "element": {
    "name": "Auto-Tune as audible vocal effect",
    "category": "production",
    "description": "..."
  },
  "song_context": {
    "title": "Believe",
    "artist": "Cher",
    "year": 1998
  },
  "known_origin_hints": [
    "Antares Auto-Tune released 1997"
  ]
}
```

`known_origin_hints` is optional context the orchestrator pulls from the seed corpus (e.g. nearby origin nodes). Helps the researcher anchor without biasing it.

### Output
```json
{
  "chain": [
    {
      "step": 1,
      "node_title": "Believe",
      "node_artist": "Cher",
      "node_year": 1998,
      "node_kind": "song",
      "description": "Dance-pop single, the first mainstream commercial recording to use Auto-Tune as a deliberate audible vocal effect.",
      "metadata": {"producer": "Mark Taylor, Brian Rawling"},
      "step_element_name": "Auto-Tune at retune speed zero",
      "edge_type": null,
      "edge_to_previous_step": null,
      "rationale": "Anchor — this is the song under study.",
      "sources": []
    },
    {
      "step": 2,
      "node_title": "Auto-Tune",
      "node_artist": null,
      "node_year": 1997,
      "node_kind": "instrument",
      "description": "Pitch correction software by Antares Audio Technologies, first released in 1997.",
      "metadata": {"manufacturer": "Antares Audio Technologies", "inventor": "Andy Hildebrand"},
      "step_element_name": null,
      "edge_type": "first_used_on",
      "edge_to_previous_step": "Believe was the first mainstream commercial use of Auto-Tune as an audible vocal effect.",
      "rationale": "Producer Mark Taylor confirmed in interviews that the vocoder-like effect was Auto-Tune set to retune speed 0.",
      "sources": [
        {
          "url": "https://www.soundonsound.com/people/cher-believe",
          "source_type": "interview",
          "quote": "We set the retune speed to zero and it produced that hard snap...",
          "author": "Sound on Sound editorial",
          "published_year": 1999
        }
      ]
    }
  ],
  "terminates_at_origin": true,
  "is_contested": false,
  "confidence": "high",
  "notes": "Chain is well-documented in production journalism."
}
```

Chain is ordered from the input song (step 1) backward in time to the origin. 2-7 steps typical. Steps can be any node type (song, album, artist, instrument).

### Prompt's job
1. For the given element in the given song, trace its lineage backward through earlier uses to an origin point (an instrument, a foundational track, or a documented inventor).
2. **Use web_search aggressively.** At least 3 distinct searches per chain.
3. **Use web_fetch to confirm.** Don't cite a URL you haven't fetched.
4. Each step needs at least one `source` with a real `quote` from the fetched page.
5. If the lineage is contested (scholars disagree, multiple plausible origins), set `is_contested: true` and document the alternatives in `notes`.
6. If you can't reach an origin, return what you have with `terminates_at_origin: false` rather than inventing the rest.

### Success criteria
- Average chain length 3–7 steps.
- ≥80% of cited URLs are reachable (validator checks; researcher should pre-check via web_fetch).
- Chains terminate at origin nodes ≥70% of the time.
- Cost stays within target.

### Known failure modes
- **Hallucinated URLs** — the dominant failure mode. The Validator catches this, but the researcher should prefer `web_fetch` confirmation.
- **Plausible-but-wrong lineage** — model strings together "famous earlier song" + "famous instrument" without real evidence. Caught by Validator + Editor.
- **Cost blowup** from extended thinking + many tool calls. Cap with `max_tokens` and tool-use turn limits.

---

## Agent 3 — Source Validator

**Model:** `gemini-2.5-flash` (default) or `claude-sonnet-4-6` (`--sonnet-validator`)
**Tools:** Gemini `url_context` (default) or Anthropic `web_fetch` (Sonnet)
**Cost target:** ≤ $0.05 per chain
**Latency target:** < 60s

### Input
A complete Researcher output object (the `chain` array with all sources).

### Output
```json
{
  "verifications": [
    {
      "chain_step": 2,
      "source_index": 0,
      "url": "https://www.soundonsound.com/people/cher-believe",
      "validator_status": "verified",
      "fetched_ok": true,
      "claim_supported": true,
      "validator_notes": "Quote appears verbatim on page. Article confirms producer's Auto-Tune use."
    }
  ],
  "chain_assessment": {
    "overall": "verified",
    "weakest_step": 4,
    "weakest_step_reason": "Step 4 cites a forum post; not a strong source for an attribution claim.",
    "missing_evidence_steps": []
  },
  "confidence": "high",
  "notes": "All URLs reachable, primary claims supported."
}
```

`overall` ∈ `verified | partial | weak | rejected`.

### Prompt's job
1. **For every URL, fetch it.** Do not approve any source without fetching.
2. For each source:
   - Did the page load? If not → `url_dead`.
   - Is the quote actually present (or paraphrased) on the page? If not → `claim_not_found`.
   - Does the page actually support the lineage claim, or is the quote out of context? `claim_supported: true/false`.
3. Score the chain overall, identify the weakest step.
4. Be **adversarial.** Your job is to find problems. Default to skepticism. If the chain looks plausible but evidence is thin, say so.

### Success criteria
- Catches ≥95% of intentionally-fake URLs in test cases.
- Flags weak/forum/non-primary sources even when URLs are real.
- Verified rate roughly matches manual spot-checks (within 15%).

### Known failure modes
- **Rubber-stamping** — the central risk. Mitigate with: adversarial prompt framing, explicit instruction to find faults, periodic eval against known-bad chains.
- **Paywall confusion** — distinguish "page exists but I can't read body" (paywalled, neutral) from "page doesn't exist" (url_dead).
- **Quote tolerance** — paraphrased quotes are OK; use semantic match not string match.

---

## Agent 4 — Graph Integrator

**Model:** `claude-haiku-4-5`
**Tools:** none (orchestrator pre-fetches DB candidates)
**Cost target:** ≤ $0.02 per chain
**Latency target:** < 10s

### Input
```json
{
  "validated_chain": { /* Researcher chain + Validator verifications */ },
  "db_candidates": {
    "nodes": [
      {
        "candidate_for_step": 2,
        "matches": [
          {"id": 47, "title": "Auto-Tune", "artist": null, "year": 1997, "kind": "instrument", "similarity": 0.94}
        ]
      }
    ],
    "elements": [
      {
        "candidate_for_step": 2,
        "matches": [
          {"id": 213, "name": "Auto-Tune retune-speed-zero effect", "similarity": 0.88}
        ]
      }
    ]
  }
}
```

The orchestrator pre-computes candidates via `fetch_candidates()` in `integrator.py`: pg_trgm fuzzy match (`title || ' ' || coalesce(artist, '')`) for nodes (threshold: similarity >= 0.15, top 5), and Gemini `gemini-embedding-001` cosine similarity across all DB elements for the researched element (via `src/services/embedding.py`, top 5 by cosine score). Element matching uses semantic similarity — not character n-grams — so conceptually equivalent elements with different wording score correctly.

### Output (the diff)
```json
{
  "nodes": {
    "match_existing": [
      {"chain_step": 2, "existing_node_id": 47, "match_confidence": "high"}
    ],
    "create_new": [
      {"chain_step": 5, "title": "...", "artist": "...", "year": ..., "kind": "song", "description": "...", "metadata": null}
    ]
  },
  "elements": {
    "match_existing": [
      {"chain_step": 2, "existing_element_id": 213, "match_confidence": "high"}
    ],
    "create_new": [
      {"chain_step": 5, "name": "...", "category": "...", "description": "..."}
    ]
  },
  "node_elements": [
    {"node_ref": {"chain_step": 2}, "element_ref": {"chain_step": 2}, "role": "central"}
  ],
  "lineage_edges": [
    {
      "from_ref": {"chain_step": 3},
      "to_ref": {"chain_step": 2},
      "edge_type": "technique_descent",
      "confidence": "high",
      "is_contested": false,
      "rationale": "...",
      "sources": [ /* edge_sources rows with validator_status preserved */ ]
    }
  ],
  "confidence": "high",
  "notes": "Two match conflicts at low similarity; flagged for editor."
}
```

`*_ref` objects let the diff reference entities by chain step before they have IDs, then resolve at apply time.

### Prompt's job
1. For each chain step, decide: does it match an existing DB entity, or is it new?
2. Use the candidate similarities as evidence but don't blindly accept the top match — check that title+artist+year are coherent.
3. Construct the diff: matches use `existing_*_id`, new entities go in `create_new`.
4. Build the lineage edge entries from the chain, preserving the validator status of each source.

### Success criteria
- ≥95% of correct entity matches (manually spot-check).
- Doesn't create duplicate entities for slight name variations.
- Diff is structurally valid (resolvable refs, no orphan edges).

### Known failure modes
- **Duplicate creation** — model doesn't trust a 0.83 match and creates a near-duplicate. Tune the prompt to lean toward matching above 0.85.
- **False matches** — model accepts a wrong top candidate because the similarity number looked high. Require artist+year coherence check.

### Phase 5 — `media_url` auto-population (DONE)
New song nodes get `media_url` auto-populated via YouTube Data API v3 `search.list` in `apply_diff()`. Falls back to YouTube search URL on failure. See `backend/src/services/youtube.py`.

---

## Agent 5 — Editor / Critic

**Model:** `claude-sonnet-4-6`
**Tools:** none
**Cost target:** ≤ $0.03 per diff
**Latency target:** < 15s

### Input
```json
{
  "diff": { /* Integrator output */ },
  "validated_chain": { /* Researcher + Validator output */ },
  "decomposer_output": { /* original elements */ }
}
```

### Output
```json
{
  "verdict": "approve",
  "approve_for_auto_apply": true,
  "issues": [
    {
      "severity": "minor",
      "location": "lineage_edges[2]",
      "concern": "Source is a fan wiki; OK for context but not authoritative."
    }
  ],
  "summary": "Chain is well-sourced and matches existing entities cleanly.",
  "confidence": "high"
}
```

`verdict` ∈ `approve | needs_review | reject`.
`approve_for_auto_apply` is true only when verdict=approve AND no `severity: "high"` issues.

### Prompt's job
1. Read the chain, the validator output, and the diff.
2. Be **hostile**. Your job is to find reasons to reject. Examples:
   - Any edge with zero `verified` sources → high-severity issue.
   - Any chain that doesn't terminate at a sensible origin → at least medium.
   - Any duplicate-looking entity creation → high.
   - Any contested lineage presented as definitive → medium.
   - Cross-check decomposer output: are the elements being researched actually the ones decomposed? Drift = issue.
3. Issue `reject` only for fundamental problems. Use `needs_review` for "human should look."

### Success criteria
- Editor's approve/needs_review/reject distribution within 20% of manual reviewer's.
- Editor catches every chain with zero verified sources.
- Editor doesn't reject everything (calibration check — should approve clean diffs).

### Known failure modes
- **Either too lenient or too harsh** — calibrate against a labeled set of 10–20 diffs from phase 5.
- **Surface-level review** — model approves based on "looks structured" without checking source quality. Mitigate with explicit checklist in prompt.

---

## Orchestrator (no LLM)

Plain Python. Coordinates the agents and manages submission state.

### Pipeline
```
submission created (queued)
  → set status=decomposing
    → run Decomposer
    → store output, update status=researching
  → for each element in parallel (asyncio.gather):
    → run Researcher
  → store all chains, update status=validating
  → for each chain in parallel:
    → run Validator
  → store verifications, update status=integrating
  → fetch DB match candidates (pg_trgm + pgvector)
  → run Integrator → diff
  → store diff, update status=reviewing
  → run Editor
  → if editor.approve_for_auto_apply: status=auto_approved, then apply diff → status=applied
  → else: status=awaiting_human, write diff to output/diffs/{submission_id}.json
```

### Responsibilities
- Track per-stage cost; abort if cumulative cost exceeds a per-submission cap (default $1.50).
- Retry transient errors (network, rate limit) with backoff. Don't retry parse failures more than once.
- Emit progress events (rich CLI output in early phases; pubsub or polling-friendly status in API phase).
- On any agent failure, set `status=failed`, `failed_stage`, `error_message`. Don't silently fall back.

### Apply (separate function, called manually in early phases)
- Resolve all `*_ref` to real IDs in a single transaction.
- Insert new nodes/elements/node_elements.
- Auto-populate `media_url` on new song nodes via YouTube API.
- Insert lineage_edges with `submission_id` set.
- Insert edge_sources, preserving validator_status.
- Commit. If anything fails, rollback and mark submission `failed`.
