"""CLI for the Source Validator agent.

Two modes:

1. Validate an existing Researcher JSON output file:
       python scripts/run_validator.py --input path/to/researcher_output.json

2. Run Researcher then Validator end-to-end on a seed element:
       python scripts/run_validator.py --song heartless --element heartless-ammonia-avenue-loop

The end-to-end mode is the easy smoke test. Use --input when you want to
re-validate a chain you've already produced (e.g. iterating on the Validator
prompt without re-paying for Researcher tokens).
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

from src.agents.researcher import LineageResearcher
from src.agents.validator import SourceValidator

console = Console()

SEED_DIR = Path(__file__).resolve().parent.parent.parent / "seed" / "songs"

STATUS_COLOR = {
    "verified": "green",
    "quote_mismatch": "red",
    "claim_not_supported": "red",
    "url_dead": "red",
    "paywall_or_blocked": "yellow",
    "unreliable_source": "yellow",
}

OVERALL_COLOR = {
    "verified": "green",
    "partial": "yellow",
    "weak": "yellow",
    "rejected": "red",
}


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


def render_pretty(out, researcher_output: dict) -> None:
    chain = researcher_output.get("chain", [])
    overall = out.chain_assessment.get("overall", "?")
    color = OVERALL_COLOR.get(overall, "white")
    weakest = out.chain_assessment.get("weakest_step", "?")
    weakest_reason = out.chain_assessment.get("weakest_step_reason", "")
    missing = out.chain_assessment.get("missing_evidence_steps") or []

    header = f"chain assessment: [{color}][bold]{overall}[/bold][/{color}]"
    if weakest_reason:
        header += f"\nweakest: step {weakest} — {weakest_reason}"
    if missing:
        header += f"\n[yellow]missing evidence at steps:[/yellow] {missing}"
    console.print(Panel(header, title="Source Validator (Gemini)", border_style="cyan"))

    if not out.verifications:
        console.print("[yellow]no verifications returned[/yellow]")
    else:
        t = Table(show_header=True, header_style="bold", title=f"verifications ({len(out.verifications)})")
        t.add_column("step", justify="right", no_wrap=True)
        t.add_column("src#", justify="right", no_wrap=True)
        t.add_column("status", no_wrap=True)
        t.add_column("fetched", no_wrap=True)
        t.add_column("supports", no_wrap=True)
        t.add_column("url", overflow="fold")
        for v in out.verifications:
            status = v.get("validator_status", "?")
            scolor = STATUS_COLOR.get(status, "white")
            fetched = "✓" if v.get("fetched_ok") else "✗"
            supported = "✓" if v.get("claim_supported") else "✗"
            t.add_row(
                str(v.get("chain_step", "?")),
                str(v.get("source_index", "?")),
                f"[{scolor}]{status}[/{scolor}]",
                fetched,
                supported,
                v.get("url", ""),
            )
        console.print(t)
        for v in out.verifications:
            note = v.get("validator_notes")
            if note:
                console.print(
                    f"  [dim]step {v.get('chain_step')} src {v.get('source_index')}:[/dim] {note}"
                )

    if chain:
        console.print()
        for step in chain:
            n = step.get("step")
            title = step.get("song_title", "?")
            verifs = out.verifications_for_step(n) if hasattr(out, "verifications_for_step") else [
                v for v in out.verifications if v.get("chain_step") == n
            ]
            if not verifs and n != 1:
                console.print(f"  [yellow]step {n} ({title}): no verification entries[/yellow]")

    conf_color = {"high": "green", "medium": "yellow", "low": "red"}.get(out.confidence, "white")
    console.print(f"\n[bold]validator confidence:[/bold] [{conf_color}]{out.confidence}[/{conf_color}]")
    if out.notes:
        console.print(f"[bold]notes:[/bold] {out.notes}")

    llm = out.llm
    console.print(
        f"\n[dim]model={llm.model} · {llm.input_tokens} in / {llm.output_tokens} out · "
        f"${llm.cost_usd:.5f} · {llm.duration_ms}ms[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Source Validator on a Researcher chain.")
    g = parser.add_argument_group("input mode (pick one)")
    g.add_argument("--input", help="Path to a Researcher JSON output file.")
    g.add_argument("--song", help="Song slug (runs Researcher then Validator).")
    parser.add_argument("--element", help="Element slug (required with --song).")
    parser.add_argument("--hints", nargs="*", default=None, help="Optional known-origin hints.")
    parser.add_argument("--researcher-model", default="claude-sonnet-4-6")
    parser.add_argument("--validator-model", default="gemini-2.5-pro")
    parser.add_argument("--save-researcher", default=None,
                        help="In end-to-end mode, save the Researcher's JSON output here.")
    parser.add_argument("--save-validator", default=None,
                        help="Save the Validator's JSON output here.")
    parser.add_argument("--json", action="store_true", help="Print raw Validator JSON instead of pretty output.")
    args = parser.parse_args()

    # Resolve the Researcher output to validate.
    if args.input:
        researcher_output = json.loads(Path(args.input).read_text(encoding="utf-8"))
        # Allow either {"chain": [...]} (Researcher raw_json) or a wrapper with the key.
        if "chain" not in researcher_output and "raw_json" in researcher_output:
            researcher_output = researcher_output["raw_json"]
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
        console.print("[red]must supply either --input or --song/--element[/red]")
        return 2

    console.print(f"[dim]running Validator ({args.validator_model})…[/dim]")
    validator = SourceValidator(model=args.validator_model)
    out = validator.validate(researcher_output=researcher_output)

    if args.save_validator:
        Path(args.save_validator).write_text(
            json.dumps(out.raw_json, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        console.print(f"[dim]saved Validator JSON -> {args.save_validator}[/dim]")

    if args.json:
        print(json.dumps(out.raw_json, indent=2, ensure_ascii=False))
    else:
        render_pretty(out, researcher_output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
