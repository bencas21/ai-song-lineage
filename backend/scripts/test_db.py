"""Phase 0 verification: connect to Postgres, insert a row, read it back, delete it.

Run from the backend/ directory:
    python scripts/test_db.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from sqlalchemy import select, text

from src.db.models import Song
from src.db.session import SessionLocal, engine


def main() -> int:
    console = Console()

    # 1. Plain connection check + extension presence.
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar_one()
        extensions = conn.execute(
            text("SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')")
        ).scalars().all()
    console.print(f"[green]✓[/green] connected: {version.split(',')[0]}")
    console.print(f"[green]✓[/green] extensions present: {sorted(extensions)}")

    # 2. ORM round-trip on the songs table.
    with SessionLocal() as session:
        test_song = Song(
            slug="phase0-smoke-test",
            title="Phase 0 Smoke Test",
            artist="The CI Bots",
            year=2026,
            kind="song",
            notes="Inserted by scripts/test_db.py — safe to delete.",
        )
        session.add(test_song)
        session.commit()
        inserted_id = test_song.id
        console.print(f"[green]✓[/green] inserted song id={inserted_id}")

        fetched = session.scalar(select(Song).where(Song.slug == "phase0-smoke-test"))
        assert fetched is not None, "could not read back inserted row"
        console.print(
            f"[green]✓[/green] read back: {fetched.title!r} by {fetched.artist!r} ({fetched.year})"
        )

        session.delete(fetched)
        session.commit()
        console.print(f"[green]✓[/green] deleted id={inserted_id}")

    console.print("[bold green]all DB checks passed[/bold green]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
