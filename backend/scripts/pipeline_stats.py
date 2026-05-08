"""Summary stats for pipeline submission runs.

Usage:
    python scripts/pipeline_stats.py           # all submissions
    python scripts/pipeline_stats.py --last 10 # most recent 10
    python scripts/pipeline_stats.py --failed  # show error details
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from sqlalchemy import text

from src.db.session import SessionLocal

console = Console()

STATUS_COLOR = {
    "applied": "green",
    "awaiting_human": "yellow",
    "failed": "red",
    "queued": "dim",
    "decomposing": "dim",
    "researching": "dim",
    "validating": "dim",
    "integrating": "dim",
    "reviewing": "dim",
}
VERDICT_COLOR = {"approve": "green", "needs_review": "yellow", "reject": "red"}
SEVERITY_COLOR = {"high": "red", "medium": "yellow", "minor": "dim"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline submission stats.")
    parser.add_argument("--last", type=int, default=None, metavar="N",
                        help="Show only the N most recent submissions.")
    parser.add_argument("--since", default=None, metavar="DATE",
                        help="Only include submissions on or after this date (YYYY-MM-DD).")
    parser.add_argument("--failed", action="store_true",
                        help="Print error details for failed submissions.")
    args = parser.parse_args()

    with SessionLocal() as session:
        limit_clause = f"LIMIT {args.last}" if args.last else ""
        since_clause = f"WHERE created_at >= '{args.since}'" if args.since else ""
        rows = session.execute(text(f"""
            SELECT id, song_title, song_artist, song_year_hint,
                   status, cost_usd_total, cost_usd_by_agent,
                   editor_verdict, error_message, failed_stage,
                   created_at, completed_at
            FROM submissions
            {since_clause}
            ORDER BY created_at DESC
            {limit_clause}
        """)).mappings().all()

    if not rows:
        console.print("[dim]No submissions found.[/dim]")
        return 0

    # ── submission table ──────────────────────────────────────────────────
    st = Table(show_header=True, header_style="bold", title=f"submissions ({len(rows)})")
    st.add_column("id", justify="right", no_wrap=True)
    st.add_column("song", overflow="fold")
    st.add_column("status", no_wrap=True)
    st.add_column("elements", justify="right", no_wrap=True)
    st.add_column("approved", justify="right", no_wrap=True)
    st.add_column("cost (USD)", justify="right", no_wrap=True)
    st.add_column("created", no_wrap=True)

    status_counts: Counter = Counter()
    total_cost = 0.0
    all_verdicts: list[str] = []
    all_issues: list[dict] = []

    for r in rows:
        status = r["status"]
        status_counts[status] += 1
        cost = float(r["cost_usd_total"] or 0)
        total_cost += cost

        verdicts = r["editor_verdict"]
        if isinstance(verdicts, str):
            verdicts = json.loads(verdicts)
        verdicts = verdicts or []

        n_elements = len(verdicts)
        n_approved = sum(1 for v in verdicts if v.get("approve_for_auto_apply"))
        all_verdicts.extend(v.get("verdict", "") for v in verdicts)
        for v in verdicts:
            all_issues.extend(v.get("issues", []))

        sc = STATUS_COLOR.get(status, "white")
        created = str(r["created_at"])[:16] if r["created_at"] else ""
        st.add_row(
            str(r["id"]),
            f"{r['song_title']} — {r['song_artist']}"
            + (f" ({r['song_year_hint']})" if r["song_year_hint"] else ""),
            f"[{sc}]{status}[/{sc}]",
            str(n_elements) if n_elements else "[dim]-[/dim]",
            str(n_approved) if n_elements else "[dim]-[/dim]",
            f"${cost:.4f}",
            created,
        )

    console.print(st)

    # ── approval rate ─────────────────────────────────────────────────────
    terminal = sum(status_counts[s] for s in ("applied", "awaiting_human", "failed"))
    applied = status_counts["applied"]
    awaiting = status_counts["awaiting_human"]
    failed = status_counts["failed"]

    rate_str = f"{applied / terminal * 100:.0f}%" if terminal else "n/a"

    approval_table = Table(show_header=True, header_style="bold", title="overall rates")
    approval_table.add_column("metric")
    approval_table.add_column("value", justify="right")
    approval_table.add_row("submissions (terminal)", str(terminal))
    approval_table.add_row("[green]applied[/green]", str(applied))
    approval_table.add_row("[yellow]awaiting human[/yellow]", str(awaiting))
    approval_table.add_row("[red]failed[/red]", str(failed))
    approval_table.add_row("[bold]approval rate[/bold]", f"[bold]{rate_str}[/bold]")
    approval_table.add_row("total cost", f"${total_cost:.4f}")
    if terminal:
        approval_table.add_row("avg cost / submission", f"${total_cost / len(rows):.4f}")
    console.print(approval_table)

    # ── editor verdict breakdown ──────────────────────────────────────────
    if all_verdicts:
        vc = Counter(all_verdicts)
        vt = Table(show_header=True, header_style="bold", title="editor verdicts (per element)")
        vt.add_column("verdict")
        vt.add_column("count", justify="right")
        vt.add_column("pct", justify="right")
        total_v = len(all_verdicts)
        for verdict in ("approve", "needs_review", "reject"):
            n = vc.get(verdict, 0)
            color = VERDICT_COLOR.get(verdict, "white")
            vt.add_row(f"[{color}]{verdict}[/{color}]", str(n),
                       f"{n / total_v * 100:.0f}%" if total_v else "0%")
        console.print(vt)

    # ── top issue concerns ────────────────────────────────────────────────
    if all_issues:
        sev_counts: Counter = Counter(i.get("severity") for i in all_issues)
        it = Table(show_header=True, header_style="bold", title="issue breakdown")
        it.add_column("severity")
        it.add_column("count", justify="right")
        for sev in ("high", "medium", "minor"):
            n = sev_counts.get(sev, 0)
            color = SEVERITY_COLOR.get(sev, "white")
            it.add_row(f"[{color}]{sev}[/{color}]", str(n))
        console.print(it)

        # Top recurring concerns (by first 60 chars of concern text)
        concern_counts: Counter = Counter(
            i.get("concern", "")[:60] for i in all_issues
        )
        ct = Table(show_header=True, header_style="bold",
                   title="top concerns (first 60 chars)")
        ct.add_column("concern", overflow="fold")
        ct.add_column("n", justify="right", no_wrap=True)
        for concern, n in concern_counts.most_common(8):
            ct.add_row(concern, str(n))
        console.print(ct)

    # ── failed submission errors ──────────────────────────────────────────
    if args.failed:
        failed_rows = [r for r in rows if r["status"] == "failed"]
        if failed_rows:
            console.print("\n[bold red]failed submissions[/bold red]")
            for r in failed_rows:
                console.print(Panel(
                    f"stage: {r['failed_stage'] or 'unknown'}\n{r['error_message'] or '(no message)'}",
                    title=f"#{r['id']} — {r['song_title']} / {r['song_artist']}",
                    border_style="red",
                ))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
