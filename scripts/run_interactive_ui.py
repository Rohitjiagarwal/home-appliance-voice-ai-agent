"""Launch the interactive side-by-side Customer + Live Agent UI.

Defaults to safe sandbox mode (LLM_PROVIDER=mock, DB_BACKEND=memory) so you can
explore every workflow permutation immediately with zero API cost and without
touching any live PostgreSQL/MongoDB Docker data.

Examples:
    .venv\\Scripts\\python.exe scripts\\run_interactive_ui.py
    .venv\\Scripts\\python.exe scripts\\run_interactive_ui.py --use-env
    .venv\\Scripts\\python.exe scripts\\run_interactive_ui.py --llm ollama --db memory --port 8765
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.ui_server import VoiceAgentUIServer


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the interactive dual-UI simulator for the Home Appliance Voice AI Agent."
    )
    parser.add_argument(
        "--llm",
        choices=["mock", "ollama", "openai", "gemini", "env"],
        default="mock",
        help="LLM provider (default: mock). Pass 'env' to use LLM_PROVIDER from .env.",
    )
    parser.add_argument(
        "--db",
        choices=["memory", "postgres_mongo", "env"],
        default="memory",
        help="Database backend (default: memory). Pass 'env' to use DB_BACKEND from .env.",
    )
    parser.add_argument(
        "--use-env",
        action="store_true",
        help="Use both LLM_PROVIDER and DB_BACKEND from .env (shortcut for --llm env --db env).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Port to bind (default: 8765).")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the browser.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    base_settings = get_settings()

    llm_provider = base_settings.llm_provider if (args.use_env or args.llm == "env") else args.llm
    db_backend = base_settings.db_backend if (args.use_env or args.db == "env") else args.db
    settings = replace(base_settings, llm_provider=llm_provider, db_backend=db_backend)

    server = VoiceAgentUIServer(settings, host=args.host, port=args.port)
    print("=" * 68, flush=True)
    print("  Home Appliance Repair — Interactive Dual-UI Simulator", flush=True)
    print("=" * 68, flush=True)
    print(f"  URL          : {server.url}", flush=True)
    print(f"  LLM Provider : {settings.llm_provider}", flush=True)
    print(f"  DB Backend   : {settings.db_backend}", flush=True)
    print(f"  Service Date : {settings.service_date}", flush=True)
    if settings.db_backend == "memory":
        print("  Note         : Safe in-memory sandbox (SQLite + Mongo mirror).", flush=True)
        print("                 Your Docker PostgreSQL/MongoDB data is untouched.", flush=True)
    print("  Stop server  : Press Ctrl+C", flush=True)
    print("=" * 68, flush=True)

    if not args.no_browser:
        try:
            webbrowser.open(server.url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down interactive UI server...")
        server.shutdown()


if __name__ == "__main__":
    main()
