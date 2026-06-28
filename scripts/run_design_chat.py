#!/usr/bin/env python3
"""
CLI runner for the interactive design chat agent.

Usage:
    python scripts/run_design_chat.py --prompt "drop-cast ECG electrode with PEDOT:PSS"
    python scripts/run_design_chat.py --load design_runs/drop_cast/dropcast_01_strict.json
    python scripts/run_design_chat.py  # No initial design, start chatting
"""

import argparse
import os
import sys
from pathlib import Path

# Repo root for imports
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")


def main():
    parser = argparse.ArgumentParser(
        description="Interactive design chat agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Generate a design and then chat about it
  python scripts/run_design_chat.py --prompt "drop-cast ECG electrode with PEDOT:PSS"

  # Load an existing design and chat about it
  python scripts/run_design_chat.py --load design_runs/drop_cast/dropcast_01_strict.json

  # Start with no design, describe what you want in the chat
  python scripts/run_design_chat.py
        """,
    )
    parser.add_argument(
        "--prompt", type=str, default=None,
        help="Initial design prompt to generate a design",
    )
    parser.add_argument(
        "--load", type=str, default=None,
        help="Path to an existing design JSON to load",
    )
    parser.add_argument(
        "--provider", type=str, default=None,
        choices=["ollama", "claude"],
        help="LLM provider (default: from env DESIGN_LLM_PROVIDER)",
    )
    parser.add_argument(
        "--model", type=str, default=None,
        help="Model override",
    )
    parser.add_argument(
        "--two-pass", action="store_true",
        help="Use two-pass pipeline (propose → commit)",
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Suppress pipeline progress output",
    )
    parser.add_argument(
        "--chat-provider", type=str, default="ollama",
        choices=["ollama", "claude"],
        help="LLM provider for chat (intent classification, Q&A). Default: ollama",
    )

    args = parser.parse_args()

    if args.provider:
        os.environ["DESIGN_LLM_PROVIDER"] = args.provider

    if args.model:
        import src.design.design_pipeline as dp
        dp.DESIGN_LLM_MODEL_OVERRIDE = args.model

    from src.design.design_chat import run_chat

    design_provider = os.environ.get("DESIGN_LLM_PROVIDER", "ollama")
    chat_prov = args.chat_provider
    print(f"Design Chat Agent")
    print(f"  Design generation LLM: {design_provider}")
    print(f"  Chat / Q&A LLM:        {chat_prov}")
    print(f"{'─' * 40}")

    run_chat(
        initial_prompt=args.prompt,
        load_path=args.load,
        two_pass=args.two_pass,
        verbose=not args.quiet,
        chat_provider=chat_prov,
    )


if __name__ == "__main__":
    main()
