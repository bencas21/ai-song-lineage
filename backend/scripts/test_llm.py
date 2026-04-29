"""Phase 0 verification: make a real Claude call and print response + cost.

Run from the backend/ directory:
    python scripts/test_llm.py "describe the TR-808"
    python scripts/test_llm.py "describe the TR-808" --model claude-haiku-4-5
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Add backend/ to sys.path so `from src.foo import bar` works when running
# this script directly. Avoids needing `pip install -e .` for phase 0.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel

from src.services.llm import AnthropicClient


def main() -> int:
    parser = argparse.ArgumentParser(description="Test the Anthropic LLM wrapper.")
    parser.add_argument("prompt", help="The user prompt to send.")
    parser.add_argument(
        "--model",
        default="claude-sonnet-4-6",
        help="Anthropic model id (default: claude-sonnet-4-6).",
    )
    parser.add_argument(
        "--max-tokens", type=int, default=1024, help="Max output tokens (default: 1024)."
    )
    args = parser.parse_args()

    console = Console()
    console.print(f"[dim]Calling {args.model}…[/dim]")

    client = AnthropicClient()
    result = client.call(model=args.model, user=args.prompt, max_tokens=args.max_tokens)

    console.print(Panel(result.text, title="response", border_style="cyan"))
    console.print(
        f"[green]✓[/green] {result.input_tokens} in / {result.output_tokens} out "
        f"· ${result.cost_usd:.5f} · {result.duration_ms}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
