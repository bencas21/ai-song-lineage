"""Delete all submission records so accuracy stats start fresh.

Cascades to agent_runs. NULLs out submission_id on any lineage_edges
that were applied (so the graph data stays but loses its submission link).
Optionally clears output/diffs/.

Usage:
    python scripts/clear_submissions.py           # asks for confirmation
    python scripts/clear_submissions.py --yes     # skip confirmation
    python scripts/clear_submissions.py --yes --clear-diffs
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from sqlalchemy import text

from src.db.session import SessionLocal

console = Console()

OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output" / "diffs"


def main() -> int:
    parser = argparse.ArgumentParser(description="Clear all pipeline submission records.")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")
    parser.add_argument("--clear-diffs", action="store_true",
                        help="Also delete saved diff files from output/diffs/.")
    args = parser.parse_args()

    with SessionLocal() as session:
        n_subs = session.execute(text("SELECT COUNT(*) FROM submissions")).scalar_one()
        n_runs = session.execute(text("SELECT COUNT(*) FROM agent_runs")).scalar_one()
        n_edges = session.execute(
            text("SELECT COUNT(*) FROM lineage_edges WHERE submission_id IS NOT NULL")
        ).scalar_one()

    n_diffs = len(list(OUTPUT_DIR.glob("*.json"))) if OUTPUT_DIR.exists() else 0

    console.print(f"\nThis will delete:")
    console.print(f"  [bold]{n_subs}[/bold] submissions")
    console.print(f"  [bold]{n_runs}[/bold] agent_runs (cascade)")
    console.print(f"  [bold]{n_edges}[/bold] lineage_edges will have submission_id set to NULL")
    if args.clear_diffs:
        console.print(f"  [bold]{n_diffs}[/bold] diff files in output/diffs/")
    console.print()

    if not args.yes:
        confirm = input("Proceed? [y/N] ").strip().lower()
        if confirm != "y":
            console.print("[dim]Aborted.[/dim]")
            return 0

    with SessionLocal() as session:
        session.execute(
            text("UPDATE lineage_edges SET submission_id = NULL WHERE submission_id IS NOT NULL")
        )
        session.execute(text("DELETE FROM submissions"))
        session.commit()

    console.print(f"[green]Cleared {n_subs} submissions and {n_runs} agent_runs.[/green]")

    if args.clear_diffs and OUTPUT_DIR.exists():
        deleted = 0
        for f in OUTPUT_DIR.glob("*.json"):
            f.unlink()
            deleted += 1
        console.print(f"[green]Deleted {deleted} diff files from output/diffs/.[/green]")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
