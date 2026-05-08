"""CLI for the Lineage Researcher agent.

Run from backend/:
    python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop
    python scripts/run_researcher.py --song believe --element believe-autotune-effect
    python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop --json

The --song and --element args look up the element from seed/songs/<slug>.json.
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

console = Console()

SEED_DIR = Path(__file__).resolve().parent.parent.parent / "seed" / "songs"

EDGE_TYPE_COLOR = {
    "direct_sample": "bright_red",
    "instrument_use": "cyan",
    "technique_descent": "green",
    "stylistic_homage": "yellow",
    "parallel_evolution": "dim",
}

CONFIDENCE_COLOR = {"high": "green", "medium": "yellow", "low": "red"}


def load_seed_element(song_slug: str, element_slug: str) -> tuple[dict, dict, dict]:
    """Return (song_context, element, seed_song_dict)."""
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

    return song_context, match, data


def render_pretty(out, song_context: dict, element: dict) -> None:
    song_label = f"{song_context['title']} — {song_context['artist']} ({song_context['year']})"
    elem_label = element.get("name", "?")
    console.print(
        Panel(
            f"[bold]{song_label}[/bold]\n[italic]{elem_label}[/italic]",
            title="Lineage Researcher",
            border_style="cyan",
        )
    )

    chain = out.chain
    if not chain:
        console.print("[yellow]empty chain returned[/yellow]")
        return

    t = Table(show_header=True, header_style="bold", title=f"chain ({len(chain)} steps)")
    t.add_column("step", no_wrap=True, justify="right")
    t.add_column("song / instrument", min_width=28)
    t.add_column("year", no_wrap=True, justify="right")
    t.add_column("edge", no_wrap=True)
    t.add_column("element at step", min_width=22)

    for step in chain:
        n = step.get("step", "?")
        title = step.get("song_title", "?")
        artist = step.get("song_artist", "?")
        year = str(step.get("song_year") or "?")
        kind = step.get("song_kind", "song")
        elem_name = step.get("step_element_name", "")
        edge = step.get("edge_type")
        color = EDGE_TYPE_COLOR.get(edge or "", "white")
        edge_str = f"[{color}]{edge}[/{color}]" if edge else "[dim]anchor[/dim]"
        kind_tag = f" [dim]<{kind}>[/dim]" if kind != "song" else ""
        t.add_row(str(n), f"{title}{kind_tag}\n[dim]{artist}[/dim]", year, edge_str, elem_name)

    console.print(t)

    # Print edge descriptions and rationale under the table
    for step in chain[1:]:
        n = step.get("step")
        rel = step.get("edge_to_previous_step") or ""
        rat = step.get("rationale") or ""
        sources = step.get("sources") or []
        console.print(f"\n[bold]step {n}[/bold]")
        if rel:
            console.print(f"  [bold]→[/bold] {rel}")
        if rat:
            console.print(f"  [dim]{rat}[/dim]")
        for s in sources:
            url = s.get("url", "")
            stype = s.get("source_type", "")
            pub = s.get("publication") or ""
            year_pub = s.get("published_year")
            quote = (s.get("quote") or "")[:120]
            if len(s.get("quote") or "") > 120:
                quote += "…"
            year_str = f" ({year_pub})" if year_pub else ""
            console.print(f"  [blue]▸ {stype}[/blue] {pub}{year_str} — {url}")
            if quote:
                console.print(f"    [italic]\"{quote}\"[/italic]")

    conf_color = CONFIDENCE_COLOR.get(out.confidence, "white")
    origin_str = (
        "[green]✓ origin reached[/green]"
        if out.terminates_at_origin
        else "[yellow]⚠ trail went cold[/yellow]"
    )
    contested_str = " [red]CONTESTED[/red]" if out.is_contested else ""
    console.print(
        f"\n[bold]confidence:[/bold] [{conf_color}]{out.confidence}[/{conf_color}]  "
        f"{origin_str}{contested_str}"
    )
    if out.notes:
        console.print(f"[bold]notes:[/bold] {out.notes}")

    llm = out.llm
    search_info = ""
    if llm.web_search_requests or llm.web_fetch_requests:
        search_info = (
            f"· searches={llm.web_search_requests} fetches={llm.web_fetch_requests} "
        )
    console.print(
        f"\n[dim]model={llm.model} · {llm.input_tokens} in / {llm.output_tokens} out · "
        f"cache_r={llm.cache_read_tokens} cache_w={llm.cache_write_tokens} · "
        f"{search_info}${llm.cost_usd:.5f} · {llm.duration_ms}ms[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Lineage Researcher on a seed element.")
    parser.add_argument("--song", required=True, help="Song slug (e.g., heartless).")
    parser.add_argument("--element", required=True, help="Element slug (e.g., heartless-ammonia-avenue-loop).")
    parser.add_argument(
        "--hints", nargs="*", default=None,
        help="Optional known-origin hints (e.g. 'Antares Auto-Tune released 1997').",
    )
    parser.add_argument(
        "--model", default="claude-sonnet-4-6",
        help="Model id (default: claude-sonnet-4-6).",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print raw JSON instead of the pretty table."
    )
    args = parser.parse_args()

    song_context, element, _seed = load_seed_element(args.song, args.element)

    researcher = LineageResearcher(model=args.model)
    out = researcher.research(
        element={
            "name": element.get("name", ""),
            "category": element.get("category", ""),
            "description": element.get("description", ""),
        },
        song_context=song_context,
        known_origin_hints=args.hints,
    )

    if args.json:
        print(json.dumps(out.raw_json, indent=2, ensure_ascii=False))
    else:
        render_pretty(out, song_context, element)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
