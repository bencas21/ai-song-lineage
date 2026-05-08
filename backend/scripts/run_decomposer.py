"""CLI for the Element Decomposer agent.

Run from backend/:
    python scripts/run_decomposer.py "Believe" "Cher"
    python scripts/run_decomposer.py "Believe" "Cher" --year 1998
    python scripts/run_decomposer.py "Heartless" "Kanye West" --year 2008 --json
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

from src.agents.decomposer import ElementDecomposer

console = Console()


CATEGORY_COLOR = {
    "rhythm": "magenta",
    "melody": "yellow",
    "harmony": "blue",
    "timbre": "cyan",
    "production": "green",
    "vocal": "bright_magenta",
    "arrangement": "white",
    "lyric_motif": "bright_yellow",
    "instrument": "bright_cyan",
    "sample": "bright_red",
}

ROLE_STYLE = {"central": "bold", "feature": "", "background": "dim"}


def render_pretty(out, title: str, artist: str) -> None:
    song = out.song
    header = f"[bold]{song.get('title', title)}[/bold] — [italic]{song.get('artist', artist)}[/italic]"
    if song.get("year"):
        header += f" ({song['year']})"
    if song.get("album"):
        header += f"  [dim]· album: {song['album']}[/dim]"
    if song.get("kind") and song["kind"] != "song":
        header += f"  [dim]<{song['kind']}>[/dim]"
    console.print(Panel(header, border_style="cyan"))

    if not out.elements:
        console.print("[yellow]no elements returned[/yellow]")
    else:
        t = Table(show_header=True, header_style="bold", title=f"elements ({len(out.elements)})")
        t.add_column("category", no_wrap=True)
        t.add_column("name")
        t.add_column("role", no_wrap=True)
        t.add_column("spec.", no_wrap=True, justify="right")
        for e in out.elements:
            cat = e.get("category", "?")
            color = CATEGORY_COLOR.get(cat, "white")
            role = e.get("role", "")
            role_style = ROLE_STYLE.get(role, "")
            spec = e.get("specificity_score")
            spec_str = f"{spec:.2f}" if isinstance(spec, (int, float)) else "?"
            name = e.get("name", "?")
            if role_style:
                name = f"[{role_style}]{name}[/{role_style}]"
            t.add_row(f"[{color}]{cat}[/{color}]", name, role, spec_str)
        console.print(t)
        for e in out.elements:
            desc = e.get("description")
            if desc:
                console.print(f"  [dim]· {e.get('name', '?')}:[/dim] {desc}")

    conf_color = {"high": "green", "medium": "yellow", "low": "red"}.get(out.confidence, "white")
    console.print(
        f"\n[bold]confidence:[/bold] [{conf_color}]{out.confidence}[/{conf_color}]"
    )
    if out.notes:
        console.print(f"[bold]notes:[/bold] {out.notes}")

    llm = out.llm
    console.print(
        f"\n[dim]model={llm.model} · {llm.input_tokens} in / {llm.output_tokens} out · "
        f"cache_r={llm.cache_read_tokens} cache_w={llm.cache_write_tokens} · "
        f"${llm.cost_usd:.5f} · {llm.duration_ms}ms[/dim]"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Element Decomposer agent on a song.")
    parser.add_argument("title", help="Song title (e.g., 'Believe').")
    parser.add_argument("artist", help="Artist name (e.g., 'Cher').")
    parser.add_argument("--year", type=int, default=None, help="Year hint (optional).")
    parser.add_argument("--context", default=None, help="Extra context to disambiguate (optional).")
    parser.add_argument(
        "--model", default=None, help="Model id override (default: auto — Haiku with context, Sonnet without)."
    )
    parser.add_argument(
        "--json", action="store_true", help="Print raw JSON instead of the pretty table."
    )
    parser.add_argument(
        "--skip-prefetch", action="store_true",
        help="Skip Wikipedia/Genius pre-fetch (pure recall mode, uses Sonnet)."
    )
    args = parser.parse_args()

    kwargs = {}
    if args.model:
        kwargs["model"] = args.model
    decomposer = ElementDecomposer(skip_prefetch=args.skip_prefetch, **kwargs)
    out = decomposer.decompose(
        song_title=args.title,
        song_artist=args.artist,
        song_year_hint=args.year,
        extra_context=args.context,
    )

    if args.json:
        print(json.dumps(out.raw_json, indent=2))
    else:
        render_pretty(out, args.title, args.artist)
        if out.prefetch_llm:
            pf = out.prefetch_llm
            console.print(
                f"[dim]prefetch: ${pf.cost_usd:.5f} · "
                f"{pf.web_search_requests} searches · {pf.web_fetch_requests} fetches[/dim]"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
