"""CLI for the Editor / Critic agent.

Runs the full pipeline up to and including the Editor. Can also accept
pre-saved intermediate outputs to avoid re-running expensive steps.

Usage modes (cheapest first):

1. All pre-saved — zero LLM cost except Editor:
       python scripts/run_editor.py \\
           --researcher-input heartless_ammonia_chain.json \\
           --validator-input v.json \\
           --diff-input d.json

2. Skip Researcher (re-runs Validator + Integrator + Editor):
       python scripts/run_editor.py --researcher-input heartless_ammonia_chain.json

3. Full end-to-end from seed element:
       python scripts/run_editor.py --song heartless --element heartless-ammonia-avenue-loop

Add --decomposer-input to enable element drift detection.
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

from src.agents.editor import DiffEditor
from src.agents.integrator import GraphIntegrator, fetch_candidates, merge_verifications
from src.agents.researcher import LineageResearcher
from src.agents.validator import SourceValidator

console = Console()

SEED_DIR = Path(__file__).resolve().parent.parent.parent / "seed" / "songs"

CONF_COLOR = {"high": "green", "medium": "yellow", "low": "red"}
SEVERITY_COLOR = {"high": "red", "medium": "yellow", "minor": "dim"}
VERDICT_COLOR = {"approve": "green", "needs_review": "yellow", "reject": "red"}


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


def render_pretty(out) -> None:
    verdict = out.verdict
    vc = VERDICT_COLOR.get(verdict, "white")
    conf_color = CONF_COLOR.get(out.confidence, "white")

    if out.issues:
        it = Table(show_header=True, header_style="bold", title="issues")
        it.add_column("severity", no_wrap=True)
        it.add_column("location", overflow="fold")
        it.add_column("concern", overflow="fold")

        for issue in out.issues:
            sev = issue.get("severity", "?")
            sc = SEVERITY_COLOR.get(sev, "white")
            it.add_row(
                f"[{sc}]{sev}[/{sc}]",
                issue.get("location", "?"),
                issue.get("concern", "?"),
            )
        console.print(it)

    panel_text = (
        f"verdict: [{vc}][bold]{verdict}[/bold][/{vc}]"
        f"  auto_apply: [bold]{'yes' if out.approve_for_auto_apply else 'no'}[/bold]\n"
        f"confidence: [{conf_color}]{out.confidence}[/{conf_color}]\n\n"
        f"{out.summary}"
    )
    console.print(Panel(panel_text, title="Editor / Critic (Sonnet)", border_style=vc))

    llm = out.llm
    console.print(
        f"\n[dim]model={llm.model} · {llm.input_tokens} in / {llm.output_tokens} out · "
        f"${llm.cost_usd:.5f} · {llm.duration_ms}ms[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Editor / Critic on an Integrator diff.")
    g = parser.add_argument_group("input mode (pick one)")
    g.add_argument("--researcher-input", metavar="PATH", help="Path to Researcher JSON output.")
    g.add_argument("--song", help="Song slug (runs full pipeline).")
    parser.add_argument("--element", help="Element slug (required with --song).")
    parser.add_argument("--validator-input", metavar="PATH",
                        help="Pre-saved Validator JSON (skips Validator run).")
    parser.add_argument("--diff-input", metavar="PATH",
                        help="Pre-saved Integrator diff JSON (skips Integrator run).")
    parser.add_argument("--decomposer-input", metavar="PATH",
                        help="Decomposer JSON (enables element drift detection).")
    parser.add_argument("--hints", nargs="*", default=None)
    parser.add_argument("--researcher-model", default="claude-sonnet-4-6")
    parser.add_argument("--validator-model", default="gemini-2.5-pro")
    parser.add_argument("--integrator-model", default="claude-haiku-4-5")
    parser.add_argument("--editor-model", default="claude-sonnet-4-6")
    parser.add_argument("--save-researcher", metavar="PATH")
    parser.add_argument("--save-validator", metavar="PATH")
    parser.add_argument("--save-diff", metavar="PATH")
    parser.add_argument("--save-editor", metavar="PATH")
    parser.add_argument("--json", action="store_true", help="Print raw Editor JSON output.")
    args = parser.parse_args()

    # ── resolve researcher output ──────────────────────────────────────────
    if args.researcher_input:
        researcher_output = json.loads(Path(args.researcher_input).read_text(encoding="utf-8"))
        if "chain" not in researcher_output and "raw_json" in researcher_output:
            researcher_output = researcher_output["raw_json"]
        researched_element = None
    elif args.song:
        if not args.element:
            console.print("[red]--element is required when using --song[/red]")
            return 2
        song_context, element = load_seed_element(args.song, args.element)
        console.print(f"[dim]running Researcher on {args.song}/{args.element}...[/dim]")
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
            console.print(f"[dim]saved Researcher JSON -> {args.save_researcher}[/dim]")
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
        console.print(f"[dim]running Validator ({args.validator_model})...[/dim]")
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
            console.print(f"[dim]saved Validator JSON -> {args.save_validator}[/dim]")

    # ── build validated chain ──────────────────────────────────────────────
    chain = researcher_output.get("chain", [])
    validated_chain = merge_verifications(chain, verifications)

    # ── infer researched_element if not from seed ──────────────────────────
    if researched_element is None:
        step1 = next((s for s in chain if s.get("step") == 1), {})
        researched_element = {
            "name": f"element in {step1.get('song_title', 'unknown')}",
            "category": "production",
            "description": researcher_output.get("notes", ""),
        }
        console.print(
            "[yellow]warning:[/yellow] no seed element available; "
            "element description is approximate. Use --song/--element for accurate matching."
        )

    # ── resolve integrator diff ────────────────────────────────────────────
    if args.diff_input:
        diff_raw = json.loads(Path(args.diff_input).read_text(encoding="utf-8"))
        console.print(f"[dim]loaded Integrator diff from {args.diff_input}[/dim]")
    else:
        console.print("[dim]fetching DB candidates...[/dim]")
        try:
            db_candidates = fetch_candidates(chain, researched_element)
        except Exception as exc:
            console.print(f"[red]DB candidate fetch failed:[/red] {exc}")
            console.print("[yellow]continuing with empty candidates[/yellow]")
            db_candidates = {
                "songs": [{"candidate_for_step": s.get("step"), "matches": []} for s in chain],
                "elements": [{"candidate_for_step": 1, "matches": []}],
            }

        console.print(f"[dim]running Integrator ({args.integrator_model})...[/dim]")
        integrator = GraphIntegrator(model=args.integrator_model)
        iout = integrator.integrate(
            validated_chain=validated_chain,
            db_candidates=db_candidates,
            researched_element=researched_element,
            is_contested=is_contested,
        )
        diff_raw = iout.raw_json
        console.print(
            f"[dim]Integrator: confidence={iout.confidence} · ${iout.llm.cost_usd:.5f}[/dim]"
        )
        if args.save_diff:
            Path(args.save_diff).write_text(
                json.dumps(diff_raw, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            console.print(f"[dim]saved Integrator diff -> {args.save_diff}[/dim]")

    # ── load optional decomposer output ───────────────────────────────────
    decomposer_output = None
    if args.decomposer_input:
        decomposer_output = json.loads(Path(args.decomposer_input).read_text(encoding="utf-8"))
        if "raw_json" in decomposer_output:
            decomposer_output = decomposer_output["raw_json"]
        console.print(f"[dim]loaded Decomposer output from {args.decomposer_input}[/dim]")

    # ── run Editor ────────────────────────────────────────────────────────
    console.print(f"[dim]running Editor ({args.editor_model})...[/dim]")
    editor = DiffEditor(model=args.editor_model)
    out = editor.edit(
        diff=diff_raw,
        validated_chain=validated_chain,
        decomposer_output=decomposer_output,
    )

    if args.save_editor:
        Path(args.save_editor).write_text(
            json.dumps(out.raw_json, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        console.print(f"[dim]saved Editor JSON -> {args.save_editor}[/dim]")

    if args.json:
        print(json.dumps(out.raw_json, indent=2, ensure_ascii=False))
    else:
        render_pretty(out)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
