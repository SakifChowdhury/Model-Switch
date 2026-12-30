"""
launcher.py
-----------
Unified entry point for the standalone Windows executable (`model-switcher.exe`).

Modes:
  model-switcher.exe                  Start local router + interactive Mini-Harness CLI
  model-switcher.exe serve            Run only the Model Switcher API server
  model-switcher.exe harness          Run only the Mini-Harness CLI
  model-switcher.exe benchmark        Run the tool-calling reliability benchmark
  model-switcher.exe --version        Print version and exit
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Ensure both repo root and backend/ are importable in dev and PyInstaller frozen mode.
if getattr(sys, "frozen", False):
    _BUNDLE_DIR = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    _EXEC_DIR = Path(sys.executable).resolve().parent
else:
    _BUNDLE_DIR = Path(__file__).resolve().parent
    _EXEC_DIR = _BUNDLE_DIR

for _p in (str(_BUNDLE_DIR), str(_BUNDLE_DIR / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_EXEC_DIR / ".env", override=False)
load_dotenv(Path.cwd() / ".env", override=False)
load_dotenv(_EXEC_DIR / "backend" / ".env", override=False)

import httpx  # noqa: E402
import uvicorn  # noqa: E402

import app.providers  # noqa: E401, E402 - register all provider adapters
from app.main import create_app  # noqa: E402
from harness.cli import run_repl  # noqa: E402
from harness.config import HarnessConfig  # noqa: E402

APP_VERSION = "0.2.0"


def _start_router_thread(host: str, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    fastapi_app = create_app()
    uv_config = uvicorn.Config(fastapi_app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(uv_config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"http://{host}:{port}/api/v1/health", timeout=1.0)
            if r.status_code == 200:
                return server, thread
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"Model Switcher server failed to start on http://{host}:{port}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="model-switcher",
        description="Model Switcher Router + Mini-Harness standalone launcher",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Run only the Model Switcher router server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--open-docs", action="store_true", help="Open /docs in browser")

    p_harness = sub.add_parser("harness", help="Run only the Mini-Harness CLI")
    p_harness.add_argument("--base-url", default=None)
    p_harness.add_argument("--model", default=None)
    p_harness.add_argument("--workspace", default=None)
    p_harness.add_argument("--no-stream", action="store_true")
    p_harness.add_argument("--yes", action="store_true")

    p_bench = sub.add_parser("benchmark", help="Run the tool-calling benchmark suite")
    p_bench.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    p_bench.add_argument("--model", default="auto")
    p_bench.add_argument("--out", default="")

    args = parser.parse_args(argv)

    if args.version:
        print(f"model-switcher v{APP_VERSION}")
        return 0

    if args.command == "serve":
        print(f"Starting Model Switcher v{APP_VERSION} on http://{args.host}:{args.port}")
        print(f"  OpenAI API : http://{args.host}:{args.port}/v1/chat/completions")
        print(f"  API Docs   : http://{args.host}:{args.port}/docs")
        if args.open_docs:
            webbrowser.open(f"http://{args.host}:{args.port}/docs")
        uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
        return 0

    if args.command == "harness":
        ws = Path(args.workspace).resolve() if args.workspace else Path.cwd().resolve()
        cfg = HarnessConfig.from_env(workspace=ws)
        if args.base_url:
            cfg.base_url = args.base_url.rstrip("/")
        if args.model:
            cfg.model = args.model
        if args.no_stream:
            cfg.stream = False
        return run_repl(cfg, auto_approve=args.yes)

    if args.command == "benchmark":
        from backend.scripts.benchmark_tools import main as bench_main

        b_args = ["--base-url", args.base_url, "--model", args.model]
        if args.out:
            b_args.extend(["--out", args.out])
        return bench_main(b_args)

    # Default mode: start local router in background + launch Mini-Harness CLI
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Booting local Model Switcher router on http://{host}:{port} ...")
    server, thread = _start_router_thread(host, port)
    try:
        cfg = HarnessConfig.from_env(workspace=Path.cwd().resolve())
        cfg.base_url = f"http://{host}:{port}/v1"
        if not cfg.api_key and os.environ.get("ROUTER_API_KEY"):
            cfg.api_key = os.environ["ROUTER_API_KEY"]
        return run_repl(cfg)
    finally:
        server.should_exit = True
        thread.join(timeout=3.0)


if __name__ == "__main__":
    sys.exit(main())
