#!/usr/bin/env python3
"""
Start the design chat web server.

Usage:
    python scripts/run_design_server.py
    python scripts/run_design_server.py --port 8080
    python scripts/run_design_server.py --provider claude
    python scripts/run_design_server.py --no-kill-port  # do not kill process on port if busy
"""

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")


def _pids_on_port(host: str, port: int) -> list[int]:
    """Return list of PIDs listening on the given host:port."""
    try:
        # lsof -i :PORT or -i TCP:PORT; -t prints only PIDs
        out = subprocess.run(
            ["lsof", "-i", f":{port}", "-t"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return []
        return [int(pid) for pid in out.stdout.strip().split() if pid.isdigit()]
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        return []


def _kill_port_if_busy(host: str, port: int) -> bool:
    """If something is listening on host:port, kill it. Return True if we killed anything."""
    pids = _pids_on_port(host, port)
    if not pids:
        return False
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"  Killed existing process on port {port} (PID {pid})")
        except ProcessLookupError:
            pass
        except PermissionError:
            print(f"  Cannot kill process {pid} (permission denied); try running with sudo or use --no-kill-port", file=sys.stderr)
    if pids:
        time.sleep(0.5)  # give OS time to release the port
    return bool(pids)


def main():
    parser = argparse.ArgumentParser(
        description="Start the Design Chat Agent web server",
    )
    parser.add_argument(
        "--port", type=int, default=8000,
        help="Port to run on (default: 8000)",
    )
    parser.add_argument(
        "--host", type=str, default="127.0.0.1",
        help="Host to bind to (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--provider", type=str, default=None,
        choices=["ollama", "claude"],
        help="Design generation LLM provider (default: from env DESIGN_LLM_PROVIDER)",
    )
    parser.add_argument(
        "--reload", action="store_true",
        help="Enable auto-reload for development",
    )
    parser.add_argument(
        "--no-kill-port", action="store_true",
        help="Do not kill existing process on the port if busy (default: kill and restart)",
    )
    args = parser.parse_args()

    if args.provider:
        os.environ["DESIGN_LLM_PROVIDER"] = args.provider

    if not args.no_kill_port:
        _kill_port_if_busy(args.host, args.port)

    import uvicorn
    print(f"\n  ⚡ Design Chat Agent")
    print(f"  ───────────────────────────────────")
    print(f"  URL: http://{args.host}:{args.port}")
    print(f"  Design LLM: {os.environ.get('DESIGN_LLM_PROVIDER', 'ollama')}")
    print(f"  ───────────────────────────────────\n")

    uvicorn.run(
        "src.design.design_server:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
