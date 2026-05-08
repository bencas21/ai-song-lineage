"""Pretty-print the current state of the lineage graph.

Usage (from backend/):
    python scripts/inspect_db.py             # full graph
    python scripts/inspect_db.py --node tr-808   # one node's neighborhood
    python scripts/inspect_db.py --song tr-808   # alias for --node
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

from src.db.models import EdgeSource, Element, LineageEdge, Node, NodeElement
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

KIND_STYLE = {
    "song": "bold",
    "album": "bold blue",
    "artist": "bold magenta",
    "instrument": "bold cyan",
}


def stats(session) -> Table:
    counts = {
        "nodes": session.scalar(select(func.count()).select_from(Node)),
        "elements": session.scalar(select(func.count()).select_from(Element)),
        "node_elements": session.scalar(select(func.count()).select_from(NodeElement)),
        "edges": session.scalar(select(func.count()).select_from(LineageEdge)),
        "sources": session.scalar(select(func.count()).select_from(EdgeSource)),
    }
    t = Table(title="graph stats", show_header=False, box=None, pad_edge=False)
    t.add_column("k", style="dim")
    t.add_column("v", style="bold")
    for k, v in counts.items():
        t.add_row(k, str(v))
    return t


def render_node(session, node: Node) -> Tree:
    kind_style = KIND_STYLE.get(node.kind, "bold")
    header = f"[{kind_style}]{node.title}[/{kind_style}]"
    if node.artist:
        header += f" — [italic]{node.artist}[/italic]"
    if node.year:
        header += f" ({node.year})"
    header += f" [dim]<{node.kind}>[/dim]"
    header += f"  [dim]#{node.slug}[/dim]"
    tree = Tree(header)

    # Description
    if node.description:
        tree.add(f"[dim]{node.description}[/dim]")

    # Elements
    elem_rows = session.execute(
        select(Element, NodeElement.role)
        .join(NodeElement, NodeElement.element_id == Element.id)
        .where(NodeElement.node_id == node.id)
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

    # Outgoing edges (this node is the ancestor → descends INTO other nodes)
    out_edges = session.scalars(
        select(LineageEdge).where(LineageEdge.from_node_id == node.id)
    ).all()
    if out_edges:
        o_branch = tree.add("[bold green]-> descends to[/bold green]")
        for edge in out_edges:
            to_node = session.get(Node, edge.to_node_id)
            from_elem = session.get(Element, edge.from_element_id) if edge.from_element_id else None
            to_elem = session.get(Element, edge.to_element_id) if edge.to_element_id else None

            parts = []
            if from_elem:
                parts.append(f"[dim]{from_elem.name}[/dim]")
            parts.append("->")
            if to_node:
                parts.append(f"[italic]{to_node.title}[/italic]")
                if to_node.kind != "song":
                    parts.append(f"<{to_node.kind}>")
            if to_elem:
                parts.append(f"/ {to_elem.name}")
            parts.append(f"[yellow]<{edge.edge_type}, {edge.confidence}>[/yellow]")
            o_branch.add(" ".join(parts))

    # Incoming edges (this node descends FROM other nodes)
    in_edges = session.scalars(
        select(LineageEdge).where(LineageEdge.to_node_id == node.id)
    ).all()
    if in_edges:
        i_branch = tree.add("[bold blue]<- descends from[/bold blue]")
        for edge in in_edges:
            from_node = session.get(Node, edge.from_node_id)
            from_elem = session.get(Element, edge.from_element_id) if edge.from_element_id else None
            to_elem = session.get(Element, edge.to_element_id) if edge.to_element_id else None

            parts = []
            if to_elem:
                parts.append(f"{to_elem.name}")
            parts.append("<-")
            if from_node:
                parts.append(f"[italic]{from_node.title}[/italic]")
                if from_node.kind != "song":
                    parts.append(f"<{from_node.kind}>")
            if from_elem:
                parts.append(f"/ [dim]{from_elem.name}[/dim]")
            parts.append(f"[yellow]<{edge.edge_type}, {edge.confidence}>[/yellow]")
            i_branch.add(" ".join(parts))

    return tree


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect the lineage graph.")
    parser.add_argument("--node", "--song", dest="node", help="Slug of a single node to inspect.")
    args = parser.parse_args()

    with SessionLocal() as session:
        console.print(Panel(stats(session), title="music lineage db", border_style="cyan"))

        if args.node:
            node = session.scalar(select(Node).where(Node.slug == args.node))
            if node is None:
                console.print(f"[red]x[/red] no node with slug {args.node!r}")
                return 1
            console.print(render_node(session, node))
            return 0

        nodes = session.scalars(select(Node).order_by(Node.year.nulls_last(), Node.title)).all()
        if not nodes:
            console.print("[yellow]no nodes in db yet - run scripts/add_seed_song.py[/yellow]")
            return 0
        for node in nodes:
            console.print(render_node(session, node))
            console.print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
