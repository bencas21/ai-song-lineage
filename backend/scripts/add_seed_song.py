"""Load seed song JSON files into the database.

Usage (from backend/):
    python scripts/add_seed_song.py ../seed/songs/tr-808.json
    python scripts/add_seed_song.py ../seed/songs/                # whole directory

Idempotent. Re-running on the same file is safe:
  - songs and elements upsert by slug
  - song_elements link inserted with ON CONFLICT DO NOTHING
  - lineage_edges deduped by (from, to, edge_type) tuple
  - edge_sources deduped by (edge_id, url)

Order of operations across a directory:
  1. all songs
  2. all elements
  3. all song_elements links
  4. all edges + sources (so cross-file edge targets resolve)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import EdgeSource, Element, LineageEdge, Song, SongElement
from src.db.session import SessionLocal

console = Console()


def load_files(arg: Path) -> list[tuple[Path, dict]]:
    if arg.is_dir():
        paths = sorted(p for p in arg.glob("*.json") if not p.name.startswith("_"))
    else:
        paths = [arg]
    out = []
    for p in paths:
        with p.open(encoding="utf-8") as f:
            out.append((p, json.load(f)))
    return out


def upsert_song(session, data: dict) -> Song:
    s = data["song"]
    stmt = (
        pg_insert(Song)
        .values(
            slug=s["slug"],
            title=s["title"],
            artist=s["artist"],
            year=s.get("year"),
            album=s.get("album"),
            kind=s.get("kind", "song"),
            notes=s.get("notes"),
            media_url=s.get("media_url"),
        )
        .on_conflict_do_update(
            index_elements=["slug"],
            set_={
                "title": s["title"],
                "artist": s["artist"],
                "year": s.get("year"),
                "album": s.get("album"),
                "kind": s.get("kind", "song"),
                "notes": s.get("notes"),
                "media_url": s.get("media_url"),
            },
        )
    )
    session.execute(stmt)
    return session.scalar(select(Song).where(Song.slug == s["slug"]))


def upsert_element(session, e: dict) -> Element:
    stmt = (
        pg_insert(Element)
        .values(
            slug=e["slug"],
            name=e["name"],
            category=e["category"],
            description=e.get("description"),
        )
        .on_conflict_do_update(
            index_elements=["slug"],
            set_={
                "name": e["name"],
                "category": e["category"],
                "description": e.get("description"),
            },
        )
    )
    session.execute(stmt)
    return session.scalar(select(Element).where(Element.slug == e["slug"]))


def link_song_element(session, song_id: int, element_id: int, role: str | None, notes: str | None) -> None:
    stmt = (
        pg_insert(SongElement)
        .values(song_id=song_id, element_id=element_id, role=role, notes=notes)
        .on_conflict_do_update(
            index_elements=["song_id", "element_id"],
            set_={"role": role, "notes": notes},
        )
    )
    session.execute(stmt)


def sync_song_elements(session, song_id: int, current_element_ids: set[int]) -> int:
    """Remove song_element links that aren't in the JSON anymore. Returns count removed."""
    existing = session.scalars(
        select(SongElement).where(SongElement.song_id == song_id)
    ).all()
    removed = 0
    for row in existing:
        if row.element_id not in current_element_ids:
            session.delete(row)
            removed += 1
    return removed


def find_or_create_edge(
    session,
    from_song_id: int,
    from_element_id: int,
    to_song_id: int,
    to_element_id: int,
    edge_type: str,
    confidence: str,
    is_contested: bool,
    rationale: str | None,
) -> tuple[LineageEdge, bool]:
    """Returns (edge, created)."""
    existing = session.scalar(
        select(LineageEdge).where(
            LineageEdge.from_song_id == from_song_id,
            LineageEdge.from_element_id == from_element_id,
            LineageEdge.to_song_id == to_song_id,
            LineageEdge.to_element_id == to_element_id,
            LineageEdge.edge_type == edge_type,
        )
    )
    if existing is not None:
        return existing, False
    edge = LineageEdge(
        from_song_id=from_song_id,
        from_element_id=from_element_id,
        to_song_id=to_song_id,
        to_element_id=to_element_id,
        edge_type=edge_type,
        confidence=confidence,
        is_contested=is_contested,
        rationale=rationale,
        submission_id=None,
    )
    session.add(edge)
    session.flush()
    return edge, True


def sync_sources(session, edge_id: int, srcs: list[dict]) -> tuple[int, int]:
    """Replace this edge's sources with the JSON's list (keyed by URL).
    Returns (added, removed). Updates in-place rows whose URL is unchanged so
    quote/notes/etc. edits in the JSON propagate without losing validator state.
    """
    json_urls = {s["url"] for s in srcs}
    existing = session.scalars(
        select(EdgeSource).where(EdgeSource.edge_id == edge_id)
    ).all()
    existing_by_url = {row.url: row for row in existing}

    removed = 0
    for url, row in existing_by_url.items():
        if url not in json_urls:
            session.delete(row)
            removed += 1

    added = 0
    for src in srcs:
        row = existing_by_url.get(src["url"])
        if row is None:
            session.add(
                EdgeSource(
                    edge_id=edge_id,
                    url=src["url"],
                    source_type=src["source_type"],
                    quote=src.get("quote"),
                    author=src.get("author"),
                    publication=src.get("publication"),
                    published_year=src.get("published_year"),
                )
            )
            added += 1
        else:
            row.source_type = src["source_type"]
            row.quote = src.get("quote")
            row.author = src.get("author")
            row.publication = src.get("publication")
            row.published_year = src.get("published_year")
    return added, removed


def main() -> int:
    parser = argparse.ArgumentParser(description="Load seed song JSON files into the DB.")
    parser.add_argument("path", type=Path, help="A JSON file or a directory of JSON files.")
    args = parser.parse_args()

    if not args.path.exists():
        console.print(f"[red]✗[/red] not found: {args.path}")
        return 1

    files = load_files(args.path)
    if not files:
        console.print(f"[yellow]no JSON files found at {args.path}[/yellow]")
        return 0

    songs_seen = 0
    elements_seen = 0
    song_elements_unlinked = 0
    edges_created = 0
    edges_existing = 0
    sources_added = 0
    sources_removed = 0

    with SessionLocal() as session:
        # Pass 1: songs + elements + song_elements links across every file.
        for path, data in files:
            song = upsert_song(session, data)
            songs_seen += 1
            current_element_ids: set[int] = set()
            for e in data.get("elements", []):
                elem = upsert_element(session, e)
                link_song_element(session, song.id, elem.id, e.get("role"), e.get("notes"))
                current_element_ids.add(elem.id)
                elements_seen += 1
            song_elements_unlinked += sync_song_elements(session, song.id, current_element_ids)
            console.print(f"[green]✓[/green] loaded song [cyan]{data['song']['slug']}[/cyan] from {path.name}")
        session.flush()

        # Pass 2: edges + sources (now every referenced song/element exists).
        for path, data in files:
            for ed in data.get("edges", []):
                from_song = session.scalar(select(Song).where(Song.slug == ed["from_song"]))
                from_elem = session.scalar(select(Element).where(Element.slug == ed["from_element"]))
                to_song = session.scalar(select(Song).where(Song.slug == ed["to_song"]))
                to_elem = session.scalar(select(Element).where(Element.slug == ed["to_element"]))
                missing = [
                    label
                    for label, val in [
                        (f"from_song={ed['from_song']}", from_song),
                        (f"from_element={ed['from_element']}", from_elem),
                        (f"to_song={ed['to_song']}", to_song),
                        (f"to_element={ed['to_element']}", to_elem),
                    ]
                    if val is None
                ]
                if missing:
                    console.print(
                        f"[red]✗[/red] {path.name}: edge skipped, unresolved refs: {', '.join(missing)}"
                    )
                    continue

                edge, created = find_or_create_edge(
                    session,
                    from_song.id,
                    from_elem.id,
                    to_song.id,
                    to_elem.id,
                    ed["edge_type"],
                    ed.get("confidence", "medium"),
                    ed.get("is_contested", False),
                    ed.get("rationale"),
                )
                if created:
                    edges_created += 1
                else:
                    edges_existing += 1

                added, removed = sync_sources(session, edge.id, ed.get("sources", []))
                sources_added += added
                sources_removed += removed

        session.commit()

    console.print()
    console.print(
        f"[bold]Loaded[/bold]: {songs_seen} song file(s), {elements_seen} element link(s), "
        f"[red]{song_elements_unlinked} stale link(s) removed[/red]"
    )
    console.print(
        f"[bold]Edges[/bold]: [green]{edges_created} created[/green], "
        f"[dim]{edges_existing} already present[/dim]"
    )
    console.print(
        f"[bold]Sources[/bold]: [green]{sources_added} added[/green], "
        f"[red]{sources_removed} removed[/red]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
