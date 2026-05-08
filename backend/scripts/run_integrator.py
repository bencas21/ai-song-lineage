"""CLI for the Graph Integrator agent.

Three modes:

1. Validate + integrate a saved Researcher JSON (runs Validator inline):
       python scripts/run_integrator.py --researcher-input path/to/researcher.json

2. Use pre-saved Validator output (skip Validator cost):
       python scripts/run_integrator.py --researcher-input r.json --validator-input v.json

3. Run Researcher → Validator → Integrator end-to-end from a seed element:
       python scripts/run_integrator.py --song heartless --element heartless-ammonia-avenue-loop

Mode 1 is the standard smoke test path using the saved fixture:
    python scripts/run_integrator.py --researcher-input heartless_ammonia_chain.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.agents.integrator import GraphIntegrator, fetch_candidates, merge_verifications
from src.agents.researcher import LineageResearcher
from src.agents.validator import SourceValidator

console = Console()

SEED_DIR = Path(__file__).resolve().parent.parent.parent / "seed" / "songs"

CONF_COLOR = {"high": "green", "medium": "yellow", "low": "red"}


def load_seed_element(song_slug: str, element_slug: str) -> tuple[dict, dict]:
    path = SEED_DIR / f"{song_slug}.json"
    if not path.exists():
        console.print(f"[red]seed file not found:[/red] {path}")
        sys.exit(1)
    data = json.loads(path.read_text(encoding="utf-8"))
    song = data["song"]
    song_context = {
        "title": song["title"],
        "artist": song["artist"],
        "year": song["year"],
        "album": song.get("album"),
    }
    elements = data.get("elements", [])
    match = next((e for e in elements if e.get("slug") == element_slug), None)
    if match is None:
        slugs = [e.get("slug") for e in elements]
        console.print(f"[red]element slug not found:[/red] {element_slug!r}")
        console.print(f"available: {slugs}")
        sys.exit(1)
    return song_context, match


def render_pretty(out, validated_chain: list[dict]) -> None:
    conf_color = CONF_COLOR.get(out.confidence, "white")

    # ── songs ─────────────────────────────────────────────────────────────
    st = Table(show_header=True, header_style="bold", title="songs")
    st.add_column("step", justify="right", no_wrap=True)
    st.add_column("action", no_wrap=True)
    st.add_column("id / title", overflow="fold")
    st.add_column("confidence", no_wrap=True)

    for m in out.songs_match:
        sconf = m.get("match_confidence", "?")
        sc = CONF_COLOR.get(sconf, "white")
        st.add_row(
            str(m["chain_step"]),
            "[green]match[/green]",
            f"id={m['existing_song_id']}",
            f"[{sc}]{sconf}[/{sc}]",
        )
    for c in out.songs_create:
        st.add_row(
            str(c["chain_step"]),
            "[yellow]create[/yellow]",
            f"{c.get('title', '?')} — {c.get('artist', '?')} ({c.get('year', '?')})",
            "",
        )
    console.print(st)

    # ── elements ──────────────────────────────────────────────────────────
    et = Table(show_header=True, header_style="bold", title="element")
    et.add_column("action", no_wrap=True)
    et.add_column("id / name", overflow="fold")
    et.add_column("confidence", no_wrap=True)

    for m in out.elements_match:
        ec = CONF_COLOR.get(m.get("match_confidence", "?"), "white")
        et.add_row(
            "[green]match[/green]",
            f"id={m['existing_element_id']}",
            f"[{ec}]{m.get('match_confidence', '?')}[/{ec}]",
        )
    for c in out.elements_create:
        et.add_row("[yellow]create[/yellow]", c.get("name", "?"), "")
    console.print(et)

    # ── lineage edges ─────────────────────────────────────────────────────
    if out.lineage_edges:
        lt = Table(show_header=True, header_style="bold", title=f"lineage edges ({len(out.lineage_edges)})")
        lt.add_column("from→to", no_wrap=True)
        lt.add_column("type", no_wrap=True)
        lt.add_column("confidence", no_wrap=True)
        lt.add_column("sources", justify="right", no_wrap=True)
        lt.add_column("rationale", overflow="fold")

        for edge in out.lineage_edges:
            fr = edge.get("from_ref", {}).get("chain_step", "?")
            to = edge.get("to_ref", {}).get("chain_step", "?")
            ec = CONF_COLOR.get(edge.get("confidence", "?"), "white")
            lt.add_row(
                f"step {fr} → step {to}",
                edge.get("edge_type", "?"),
                f"[{ec}]{edge.get('confidence', '?')}[/{ec}]",
                str(len(edge.get("sources", []))),
                (edge.get("rationale") or "")[:80],
            )
        console.print(lt)

    # ── summary panel ─────────────────────────────────────────────────────
    header = f"integrator confidence: [{conf_color}][bold]{out.confidence}[/bold][/{conf_color}]"
    if out.notes:
        header += f"\n{out.notes}"
    console.print(Panel(header, title="Graph Integrator (Haiku)", border_style="cyan"))

    llm = out.llm
    console.print(
        f"\n[dim]model={llm.model} · {llm.input_tokens} in / {llm.output_tokens} out · "
        f"${llm.cost_usd:.5f} · {llm.duration_ms}ms[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Graph Integrator on a validated chain.")
    g = parser.add_argument_group("input mode (pick one)")
    g.add_argument("--researcher-input", metavar="PATH", help="Path to Researcher JSON output.")
    g.add_argument("--song", help="Song slug (runs full pipeline).")
    parser.add_argument("--element", help="Element slug (required with --song).")
    parser.add_argument("--validator-input", metavar="PATH",
                        help="Path to pre-saved Validator JSON (skips Validator run).")
    parser.add_argument("--hints", nargs="*", default=None)
    parser.add_argument("--researcher-model", default="claude-sonnet-4-6")
    parser.add_argument("--validator-model", default="gemini-2.5-pro")
    parser.add_argument("--integrator-model", default="claude-haiku-4-5")
    parser.add_argument("--save-researcher", metavar="PATH",
                        help="Save Researcher JSON here (end-to-end mode).")
    parser.add_argument("--save-validator", metavar="PATH",
                        help="Save Validator JSON here.")
    parser.add_argument("--save-diff", metavar="PATH",
                        help="Save Integrator diff JSON here.")
    parser.add_argument("--json", action="store_true", help="Print raw Integrator JSON diff.")
    args = parser.parse_args()

    # ── resolve researcher output ──────────────────────────────────────────
    if args.researcher_input:
        researcher_output = json.loads(Path(args.researcher_input).read_text(encoding="utf-8"))
        if "chain" not in researcher_output and "raw_json" in researcher_output:
            researcher_output = researcher_output["raw_json"]
        researched_element = None  # will be inferred from chain anchor below
    elif args.song:
        if not args.element:
            console.print("[red]--element is required when using --song[/red]")
            return 2
        song_context, element = load_seed_element(args.song, args.element)
        console.print(f"[dim]running Researcher on {args.song}/{args.element}…[/dim]")
        researcher = LineageResearcher(model=args.researcher_model)
        rout = researcher.research(
            element={
                "name": element.get("name", ""),
                "category": element.get("category", ""),
                "description": element.get("description", ""),
            },
            song_context=song_context,
            known_origin_hints=args.hints,
        )
        researcher_output = rout.raw_json
        researched_element = {
            "name": element.get("name", ""),
            "category": element.get("category", ""),
            "description": element.get("description", ""),
        }
        console.print(
            f"[dim]Researcher: {len(rout.chain)} steps · "
            f"searches={rout.llm.web_search_requests} fetches={rout.llm.web_fetch_requests} · "
            f"${rout.llm.cost_usd:.5f}[/dim]"
        )
        if args.save_researcher:
            Path(args.save_researcher).write_text(
                json.dumps(researcher_output, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            console.print(f"[dim]saved Researcher JSON → {args.save_researcher}[/dim]")
    else:
        console.print("[red]must supply either --researcher-input or --song/--element[/red]")
        return 2

    # ── resolve validator output ───────────────────────────────────────────
    if args.validator_input:
        validator_raw = json.loads(Path(args.validator_input).read_text(encoding="utf-8"))
        verifications = validator_raw.get("verifications", [])
        is_contested = researcher_output.get("is_contested", False)
        console.print(f"[dim]loaded Validator output from {args.validator_input}[/dim]")
    else:
        console.print(f"[dim]running Validator ({args.validator_model})…[/dim]")
        validator = SourceValidator(model=args.validator_model)
        vout = validator.validate(researcher_output=researcher_output)
        verifications = vout.verifications
        is_contested = researcher_output.get("is_contested", False)
        console.print(
            f"[dim]Validator: {vout.overall} · confidence={vout.confidence} · "
            f"${vout.llm.cost_usd:.5f}[/dim]"
        )
        if args.save_validator:
            Path(args.save_validator).write_text(
                json.dumps(vout.raw_json, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            console.print(f"[dim]saved Validator JSON → {args.save_validator}[/dim]")

    # ── build validated chain with merged verifications ────────────────────
    chain = researcher_output.get("chain", [])
    validated_chain = merge_verifications(chain, verifications)

    # ── infer researched_element from chain step 1 if not from seed ────────
    if researched_element is None:
        # When loading from --researcher-input, the element isn't stored in the
        # Researcher JSON. Reconstruct a best-effort descriptor from the chain.
        # The Researcher's rationale and step 1 title are the best we have.
        step1 = next((s for s in chain if s.get("step") == 1), {})
        researched_element = {
            "name": f"element in {step1.get('song_title', 'unknown')}",
            "category": "production",
            "description": researcher_output.get("notes", ""),
        }
        console.print(
            "[yellow]warning:[/yellow] no seed element available for --researcher-input mode; "
            "element description is approximate. Use --song/--element for accurate element matching."
        )

    # ── fetch DB candidates ────────────────────────────────────────────────
    console.print("[dim]fetching DB candidates…[/dim]")
    try:
        db_candidates = fetch_candidates(chain, researched_element)
    except Exception as exc:
        console.print(f"[red]DB candidate fetch failed:[/red] {exc}")
        console.print("[yellow]continuing with empty candidates (Integrator will create all nodes)[/yellow]")
        db_candidates = {
            "songs": [{"candidate_for_step": s.get("step"), "matches": []} for s in chain],
            "elements": [{"candidate_for_step": 1, "matches": []}],
        }

    total_song_matches = sum(len(c["matches"]) for c in db_candidates["songs"])
    total_elem_matches = len(db_candidates["elements"][0]["matches"]) if db_candidates["elements"] else 0
    console.print(
        f"[dim]candidates: {total_song_matches} song matches across {len(chain)} steps, "
        f"{total_elem_matches} element matches[/dim]"
    )

    # ── run Integrator ─────────────────────────────────────────────────────
    console.print(f"[dim]running Integrator ({args.integrator_model})…[/dim]")
    integrator = GraphIntegrator(model=args.integrator_model)
    out = integrator.integrate(
        validated_chain=validated_chain,
        db_candidates=db_candidates,
        researched_element=researched_element,
        is_contested=is_contested,
    )

    if args.save_diff:
        Path(args.save_diff).write_text(
            json.dumps(out.raw_json, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        console.print(f"[dim]saved Integrator diff -> {args.save_diff}[/dim]")

    if args.json:
        print(json.dumps(out.raw_json, indent=2, ensure_ascii=False))
    else:
        render_pretty(out, validated_chain)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
