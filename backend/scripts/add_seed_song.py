"""Load seed node JSON files into the database.

Usage (from backend/):
    python scripts/add_seed_song.py ../seed/songs/tr-808.json
    python scripts/add_seed_song.py ../seed/songs/                # whole directory

Idempotent. Re-running on the same file is safe:
  - nodes upsert by slug
  - elements upsert by slug
  - node_elements link inserted with ON CONFLICT DO NOTHING
  - lineage_edges deduped by (from, to, edge_type) tuple
  - edge_sources deduped by (edge_id, url)

Order of operations across a directory:
  1. all nodes
  2. all elements
  3. all node_elements links
  4. all edges + sources (so cross-file edge targets resolve)

Accepts both "song" and "node" as the top-level key for backward compat.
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

from src.db.models import EdgeSource, Element, LineageEdge, Node, NodeElement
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


def _get_node_data(data: dict) -> dict:
    """Extract node data from either 'node' or 'song' top-level key."""
    return data.get("node", data.get("song", {}))


def upsert_node(session, data: dict) -> Node:
    n = _get_node_data(data)
    stmt = (
        pg_insert(Node)
        .values(
            slug=n["slug"],
            title=n["title"],
            artist=n.get("artist"),
            year=n.get("year"),
            album=n.get("album"),
            kind=n.get("kind", "song"),
            description=n.get("description"),
            metadata_=n.get("metadata"),
            genres=n.get("genres"),
            notes=n.get("notes"),
            media_url=n.get("media_url"),
        )
        .on_conflict_do_update(
            index_elements=["slug"],
            set_={
                "title": n["title"],
                "artist": n.get("artist"),
                "year": n.get("year"),
                "album": n.get("album"),
                "kind": n.get("kind", "song"),
                "description": n.get("description"),
                "metadata": n.get("metadata"),
                "genres": n.get("genres"),
                "notes": n.get("notes"),
                "media_url": n.get("media_url"),
            },
        )
    )
    session.execute(stmt)
    return session.scalar(select(Node).where(Node.slug == n["slug"]))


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


def link_node_element(session, node_id: int, element_id: int, role: str | None, notes: str | None) -> None:
    stmt = (
        pg_insert(NodeElement)
        .values(node_id=node_id, element_id=element_id, role=role, notes=notes)
        .on_conflict_do_update(
            index_elements=["node_id", "element_id"],
            set_={"role": role, "notes": notes},
        )
    )
    session.execute(stmt)


def sync_node_elements(session, node_id: int, current_element_ids: set[int]) -> int:
    """Remove node_element links that aren't in the JSON anymore. Returns count removed."""
    existing = session.scalars(
        select(NodeElement).where(NodeElement.node_id == node_id)
    ).all()
    removed = 0
    for row in existing:
        if row.element_id not in current_element_ids:
            session.delete(row)
            removed += 1
    return removed


def find_or_create_edge(
    session,
    from_node_id: int,
    from_element_id: int | None,
    to_node_id: int,
    to_element_id: int | None,
    edge_type: str,
    confidence: str,
    is_contested: bool,
    rationale: str | None,
) -> tuple[LineageEdge, bool]:
    """Returns (edge, created)."""
    query = select(LineageEdge).where(
        LineageEdge.from_node_id == from_node_id,
        LineageEdge.to_node_id == to_node_id,
        LineageEdge.edge_type == edge_type,
    )
    if from_element_id is not None:
        query = query.where(LineageEdge.from_element_id == from_element_id)
    if to_element_id is not None:
        query = query.where(LineageEdge.to_element_id == to_element_id)

    existing = session.scalar(query)
    if existing is not None:
        return existing, False
    edge = LineageEdge(
        from_node_id=from_node_id,
        from_element_id=from_element_id,
        to_node_id=to_node_id,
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
    parser = argparse.ArgumentParser(description="Load seed node JSON files into the DB.")
    parser.add_argument("path", type=Path, help="A JSON file or a directory of JSON files.")
    args = parser.parse_args()

    if not args.path.exists():
        console.print(f"[red]x[/red] not found: {args.path}")
        return 1

    files = load_files(args.path)
    if not files:
        console.print(f"[yellow]no JSON files found at {args.path}[/yellow]")
        return 0

    nodes_seen = 0
    elements_seen = 0
    node_elements_unlinked = 0
    edges_created = 0
    edges_existing = 0
    sources_added = 0
    sources_removed = 0

    with SessionLocal() as session:
        # Pass 1: nodes + elements + node_elements links across every file.
        for path, data in files:
            node = upsert_node(session, data)
            nodes_seen += 1
            current_element_ids: set[int] = set()
            for e in data.get("elements", []):
                elem = upsert_element(session, e)
                link_node_element(session, node.id, elem.id, e.get("role"), e.get("notes"))
                current_element_ids.add(elem.id)
                elements_seen += 1
            node_elements_unlinked += sync_node_elements(session, node.id, current_element_ids)
            node_data = _get_node_data(data)
            console.print(f"[green]ok[/green] loaded node [cyan]{node_data['slug']}[/cyan] ({node_data.get('kind', 'song')}) from {path.name}")
        session.flush()

        # Pass 2: edges + sources (now every referenced node/element exists).
        for path, data in files:
            for ed in data.get("edges", []):
                # Support both old format (from_song/to_song) and new (from_node/to_node)
                from_node_slug = ed.get("from_node", ed.get("from_song"))
                to_node_slug = ed.get("to_node", ed.get("to_song"))
                from_elem_slug = ed.get("from_element")
                to_elem_slug = ed.get("to_element")

                from_node = session.scalar(select(Node).where(Node.slug == from_node_slug))
                to_node = session.scalar(select(Node).where(Node.slug == to_node_slug))

                # Element refs are optional for non-song edges
                from_elem = None
                to_elem = None
                if from_elem_slug:
                    from_elem = session.scalar(select(Element).where(Element.slug == from_elem_slug))
                if to_elem_slug:
                    to_elem = session.scalar(select(Element).where(Element.slug == to_elem_slug))

                missing = []
                if from_node is None:
                    missing.append(f"from_node={from_node_slug}")
                if to_node is None:
                    missing.append(f"to_node={to_node_slug}")
                if from_elem_slug and from_elem is None:
                    missing.append(f"from_element={from_elem_slug}")
                if to_elem_slug and to_elem is None:
                    missing.append(f"to_element={to_elem_slug}")

                if missing:
                    console.print(
                        f"[red]x[/red] {path.name}: edge skipped, unresolved refs: {', '.join(missing)}"
                    )
                    continue

                # Map old edge type names to new
                edge_type = ed["edge_type"]
                if edge_type == "direct_sample":
                    edge_type = "sampled"
                elif edge_type == "instrument_use":
                    edge_type = "technique_descent"

                edge, created = find_or_create_edge(
                    session,
                    from_node.id,
                    from_elem.id if from_elem else None,
                    to_node.id,
                    to_elem.id if to_elem else None,
                    edge_type,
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
        f"[bold]Loaded[/bold]: {nodes_seen} node file(s), {elements_seen} element link(s), "
        f"[red]{node_elements_unlinked} stale link(s) removed[/red]"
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
