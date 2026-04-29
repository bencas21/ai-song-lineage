"""Pretty-print the current state of the lineage graph.

Usage (from backend/):
    python scripts/inspect_db.py             # full graph
    python scripts/inspect_db.py --song tr-808   # one song's neighborhood
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.tree import Tree
from sqlalchemy import func, select

from src.db.models import EdgeSource, Element, LineageEdge, Song, SongElement
from src.db.session import SessionLocal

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


def stats(session) -> Table:
    counts = {
        "songs": session.scalar(select(func.count()).select_from(Song)),
        "elements": session.scalar(select(func.count()).select_from(Element)),
        "song_elements": session.scalar(select(func.count()).select_from(SongElement)),
        "edges": session.scalar(select(func.count()).select_from(LineageEdge)),
        "sources": session.scalar(select(func.count()).select_from(EdgeSource)),
    }
    t = Table(title="graph stats", show_header=False, box=None, pad_edge=False)
    t.add_column("k", style="dim")
    t.add_column("v", style="bold")
    for k, v in counts.items():
        t.add_row(k, str(v))
    return t


def render_song(session, song: Song) -> Tree:
    header = f"[bold]{song.title}[/bold] — [italic]{song.artist}[/italic]"
    if song.year:
        header += f" ({song.year})"
    if song.kind != "song":
        header += f" [dim]<{song.kind}>[/dim]"
    header += f"  [dim]#{song.slug}[/dim]"
    tree = Tree(header)

    # Elements
    elem_rows = session.execute(
        select(Element, SongElement.role)
        .join(SongElement, SongElement.element_id == Element.id)
        .where(SongElement.song_id == song.id)
        .order_by(Element.category, Element.name)
    ).all()
    if elem_rows:
        e_branch = tree.add("[bold]elements[/bold]")
        for elem, role in elem_rows:
            color = CATEGORY_COLOR.get(elem.category, "white")
            line = f"[{color}]{elem.category}[/{color}] · {elem.name}"
            if role:
                line += f" [dim]({role})[/dim]"
            e_branch.add(line)

    # Outgoing edges (this song's elements descend INTO other songs)
    out_edges = session.execute(
        select(LineageEdge, Element, Song, Element.name.label("to_elem_name"))
        .join(Element, Element.id == LineageEdge.from_element_id)
        .join(Song, Song.id == LineageEdge.to_song_id)
        .where(LineageEdge.from_song_id == song.id)
    ).all()
    # Re-query the to_element names properly.
    out_branch_added = False
    for edge, from_elem, to_song, _ in out_edges:
        to_elem = session.get(Element, edge.to_element_id)
        if not out_branch_added:
            o_branch = tree.add("[bold green]→ descends to[/bold green]")
            out_branch_added = True
        o_branch.add(
            f"[dim]{from_elem.name}[/dim] → [italic]{to_song.title}[/italic] / {to_elem.name} "
            f"[yellow]<{edge.edge_type}, {edge.confidence}>[/yellow]"
        )

    # Incoming edges (this song's elements descend FROM other songs)
    in_edges = session.execute(
        select(LineageEdge, Element, Song)
        .join(Element, Element.id == LineageEdge.to_element_id)
        .join(Song, Song.id == LineageEdge.from_song_id)
        .where(LineageEdge.to_song_id == song.id)
    ).all()
    in_branch_added = False
    for edge, to_elem, from_song in in_edges:
        from_elem = session.get(Element, edge.from_element_id)
        if not in_branch_added:
            i_branch = tree.add("[bold blue]← descends from[/bold blue]")
            in_branch_added = True
        i_branch.add(
            f"{to_elem.name} ← [italic]{from_song.title}[/italic] / [dim]{from_elem.name}[/dim] "
            f"[yellow]<{edge.edge_type}, {edge.confidence}>[/yellow]"
        )

    return tree


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect the lineage graph.")
    parser.add_argument("--song", help="Slug of a single song to inspect.")
    args = parser.parse_args()

    with SessionLocal() as session:
        console.print(Panel(stats(session), title="music lineage db", border_style="cyan"))

        if args.song:
            song = session.scalar(select(Song).where(Song.slug == args.song))
            if song is None:
                console.print(f"[red]✗[/red] no song with slug {args.song!r}")
                return 1
            console.print(render_song(session, song))
            return 0

        songs = session.scalars(select(Song).order_by(Song.year.nulls_last(), Song.title)).all()
        if not songs:
            console.print("[yellow]no songs in db yet — run scripts/add_seed_song.py[/yellow]")
            return 0
        for song in songs:
            console.print(render_song(session, song))
            console.print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
