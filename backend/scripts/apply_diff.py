"""Apply a saved Integrator diff to the database.

Used when a diff was routed to output/diffs/ for human review. After
inspecting the diff, run this script to apply it.

Usage:
    python scripts/apply_diff.py output/diffs/42-ammonia-avenue-sample.json --submission-id 42
    python scripts/apply_diff.py path/to/diff.json --submission-id 42
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console

from src.agents.orchestrator import apply_diff

console = Console()


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply a saved diff to the database.")
    parser.add_argument("diff_path", help="Path to the diff JSON file.")
    parser.add_argument("--submission-id", type=int, required=True,
                        help="Submission ID to associate the edges with.")
    args = parser.parse_args()

    path = Path(args.diff_path)
    if not path.exists():
        console.print(f"[red]file not found:[/red] {path}")
        return 1

    diff = json.loads(path.read_text(encoding="utf-8"))

    console.print(f"[dim]applying diff from {path.name} (submission_id={args.submission_id})...[/dim]")
    try:
        apply_diff(args.submission_id, diff)
        console.print("[green]applied successfully[/green]")
        return 0
    except Exception as exc:
        console.print(f"[red]apply failed:[/red] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
