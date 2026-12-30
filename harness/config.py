"""
harness/config.py
-----------------
Configuration for the Mini-Harness, loaded from environment variables (and
optional .env file). Never hardcodes API keys.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv_file(path: Path) -> None:
    """Minimal .env loader (no external dependency required; does not overwrite env)."""
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


@dataclass
class HarnessConfig:
    """Runtime settings for the coding harness."""

    base_url: str = "http://localhost:8000/v1"
    api_key: str = ""
    model: str = "auto"
    workspace: Path = field(default_factory=lambda: Path.cwd().resolve())

    # Guardrail budgets
    max_steps_per_turn: int = 25
    max_tokens_per_turn: int = 150_000
    max_stream_retries: int = 2

    # Context management
    max_tool_output_chars: int = 8_000
    compact_at_tokens: int = 24_000
    keep_recent_messages: int = 8

    # Transport & execution
    request_timeout_seconds: float = 120.0
    shell_timeout_seconds: float = 60.0
    stream: bool = True
    temperature: float | None = 0.2
    max_tokens: int | None = 4096

    @classmethod
    def from_env(cls, workspace: Path | None = None) -> "HarnessConfig":
        ws = (workspace or Path.cwd()).resolve()

        # Load settings ONLY from the app's own config directory (never from the
        # untrusted workspace being edited, which could hijack HARNESS_BASE_URL).
        explicit_cfg = os.environ.get("HARNESS_CONFIG_FILE")
        if explicit_cfg:
            _load_dotenv_file(Path(explicit_cfg))
        else:
            _load_dotenv_file(Path.home() / ".config" / "model-switch" / ".env")
            if os.environ.get("LOCALAPPDATA"):
                _load_dotenv_file(Path(os.environ["LOCALAPPDATA"]) / "ModelSwitcher" / ".env")

        base_url = (
            os.environ.get("HARNESS_BASE_URL")
            or os.environ.get("ROUTER_BASE_URL")
            or "http://localhost:8000/v1"
        ).rstrip("/")

        # Never fall back to OPENAI_API_KEY as the router key.
        api_key = (
            os.environ.get("HARNESS_API_KEY")
            or os.environ.get("ROUTER_API_KEY")
            or ""
        )

        model = os.environ.get("HARNESS_MODEL", "auto")

        return cls(
            base_url=base_url,
            api_key=api_key,
            model=model,
            workspace=ws,
            max_steps_per_turn=int(os.environ.get("HARNESS_MAX_STEPS", "25")),
            max_tokens_per_turn=int(os.environ.get("HARNESS_MAX_TOKENS", "150000")),
            max_tool_output_chars=int(os.environ.get("HARNESS_MAX_TOOL_CHARS", "8000")),
            compact_at_tokens=int(os.environ.get("HARNESS_COMPACT_AT", "24000")),
            request_timeout_seconds=float(os.environ.get("HARNESS_TIMEOUT", "120")),
            shell_timeout_seconds=float(os.environ.get("HARNESS_SHELL_TIMEOUT", "60")),
            stream=os.environ.get("HARNESS_STREAM", "true").lower() not in ("0", "false", "no"),
        )
