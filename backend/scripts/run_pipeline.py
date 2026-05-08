"""Full pipeline CLI — Decomposer → Researcher → Validator → Integrator → Editor.

Usage:
    python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008
    python scripts/run_pipeline.py "Believe" "Cher" --year 1998 --max-elements 2
    python scripts/run_pipeline.py "Planet Rock" "Afrika Bambaataa" --sonnet-validator
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.agents.orchestrator import Orchestrator
from src.agents.researcher import GeminiLineageResearcher, LineageResearcher
from src.agents.validator import AnthropicSourceValidator, SourceValidator

console = Console()

CONF_COLOR = {"high": "green", "medium": "yellow", "low": "red"}
VERDICT_COLOR = {"approve": "green", "needs_review": "yellow", "reject": "red"}
SEVERITY_COLOR = {"high": "red", "medium": "yellow", "minor": "dim"}
STATUS_COLOR = {
    "applied": "green", "awaiting_human": "yellow",
    "partial": "yellow", "failed": "red",
}


def render_result(result) -> None:
    status_color = STATUS_COLOR.get(result.status, "white")

    # ── per-element summary ────────────────────────────────────────────────
    if result.elements:
        et = Table(show_header=True, header_style="bold", title="elements")
        et.add_column("element", overflow="fold")
        et.add_column("verdict", no_wrap=True)
        et.add_column("auto_apply", no_wrap=True)
        et.add_column("issues", justify="right", no_wrap=True)
        et.add_column("applied", no_wrap=True)
        et.add_column("diff / error", overflow="fold")

        for er in result.elements:
            vc = VERDICT_COLOR.get(er.verdict, "white")
            high = sum(1 for i in er.issues if i.get("severity") == "high")
            med = sum(1 for i in er.issues if i.get("severity") == "medium")
            issue_str = ""
            if high:
                issue_str += f"[red]{high}H[/red] "
            if med:
                issue_str += f"[yellow]{med}M[/yellow]"
            applied_str = "[green]yes[/green]" if er.applied else "[dim]no[/dim]"
            tail = Path(er.diff_path).name if er.diff_path else (er.error or "")
            et.add_row(
                er.element.get("name", "?"),
                f"[{vc}]{er.verdict}[/{vc}]",
                "[green]yes[/green]" if er.approve_for_auto_apply else "[dim]no[/dim]",
                issue_str or "[dim]none[/dim]",
                applied_str,
                tail,
            )
        console.print(et)

    # ── cost breakdown ────────────────────────────────────────────────────
    ct = Table(show_header=True, header_style="bold", title="cost breakdown")
    ct.add_column("agent", no_wrap=True)
    ct.add_column("cost (USD)", justify="right", no_wrap=True)
    for agent, cost in sorted(result.cost_by_agent.items()):
        ct.add_row(agent, f"${cost:.5f}")
    console.print(ct)

    # ── summary panel ─────────────────────────────────────────────────────
    n_applied = sum(1 for er in result.elements if er.applied)
    n_pending = sum(1 for er in result.elements if not er.applied and not er.error)

    grounding_str = (
        f"  grounding_searches: [dim]{result.grounding_requests_total}[/dim]"
        if result.grounding_requests_total else ""
    )
    body = (
        f"status: [{status_color}][bold]{result.status}[/bold][/{status_color}]  "
        f"submission_id: [bold]{result.submission_id}[/bold]\n"
        f"applied: {n_applied}  pending_review: {n_pending}  "
        f"total_cost: [bold]${result.total_cost_usd:.4f}[/bold]{grounding_str}"
    )
    if result.error:
        body += f"\n[red]error:[/red] {result.error}"

    console.print(Panel(body, title="Pipeline Result", border_style=status_color))

    if n_pending:
        console.print(
            "\n[yellow]Diffs saved to output/diffs/ — run apply_diff.py to apply manually.[/yellow]"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the full lineage pipeline for a song."
    )
    parser.add_argument("song", help="Song title")
    parser.add_argument("artist", help="Artist name")
    parser.add_argument("--year", type=int, default=None)
    parser.add_argument("--max-elements", type=int, default=None,
                        help="Cap number of elements to research (saves cost during testing)")
    parser.add_argument("--cost-cap", type=float, default=None,
                        help="Override cost cap in USD (default: from .env)")
    parser.add_argument("--max-parallel", type=int, default=3,
                        help="Max parallel Researcher/Validator calls")
    parser.add_argument("--verbose", action="store_true",
                        help="Print per-agent reasoning: chain steps, source verdicts, match decisions, editor issues")
    parser.add_argument("--extra-context", default=None,
                        help="Optional description of the song to help the Decomposer with obscure tracks (e.g. 'distorted 808 trap beat, pitched-down vocal chops')")
    parser.add_argument("--sonnet-researcher", action="store_true",
                        help="Use Claude Sonnet as Researcher (default: Gemini)")
    parser.add_argument("--sonnet-validator", action="store_true",
                        help="Use Claude Sonnet as Validator (default: Gemini)")
    args = parser.parse_args()

    console.print(
        f"\n[bold]Running pipeline:[/bold] {args.song!r} by {args.artist!r}"
        + (f" ({args.year})" if args.year else "")
    )
    if args.max_elements:
        console.print(f"[dim]limiting to {args.max_elements} element(s)[/dim]")

    researcher = LineageResearcher() if args.sonnet_researcher else GeminiLineageResearcher()
    validator = AnthropicSourceValidator() if args.sonnet_validator else SourceValidator()

    r_label = "Claude Sonnet" if args.sonnet_researcher else "Gemini"
    v_label = "Claude Sonnet" if args.sonnet_validator else "Gemini"
    console.print(f"[dim]mode: {r_label} researcher + {v_label} validator[/dim]")

    def on_progress(stage: str, msg: str) -> None:
        stage_color = {
            "decomposing": "cyan", "researching": "blue", "validating": "magenta",
            "integrating": "yellow", "reviewing": "red", "applying": "green",
            "pending": "dim",
        }.get(stage, "white")
        console.print(f"  [{stage_color}]{stage}[/{stage_color}]  {msg}")

    orchestrator = Orchestrator(
        cost_cap_usd=args.cost_cap,
        max_parallel=args.max_parallel,
        researcher=researcher,
        validator=validator,
    )

    result = orchestrator.run(
        song_title=args.song,
        song_artist=args.artist,
        song_year=args.year,
        max_elements=args.max_elements,
        extra_context=args.extra_context,
        on_progress=on_progress,
        verbose=args.verbose,
    )

    console.print()
    render_result(result)

    return 0 if result.status in ("applied", "awaiting_human") else 1


if __name__ == "__main__":
    raise SystemExit(main())
