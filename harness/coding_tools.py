"""
harness/coding_tools.py
-----------------------
Core coding toolkit for the Mini-Harness:
  - list_files  (read-only)
  - read_file   (read-only)
  - write_file  (requires approval)
  - edit_file   (requires approval)
  - shell       (requires approval)

All file operations are confined to the configured workspace directory.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from harness.tools import Tool

_IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    ".pytest_cache",
    "dist",
    "build",
}


_SENSITIVE_ENV_TOKENS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "AUTH",
    "DATABASE_URL",
)

_SENSITIVE_FILENAMES = {
    ".env",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "credentials.json",
    "secrets.json",
}

_SENSITIVE_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".jks"}


def _sanitized_shell_env() -> dict[str, str]:
    """Return a copy of os.environ with API keys, tokens, and secrets stripped."""
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(tok in ku for tok in _SENSITIVE_ENV_TOKENS):
            continue
        clean[k] = v
    return clean


def _is_sensitive_path(path: Path) -> bool:
    name = path.name.lower()
    if name in (".env.example", ".env.sample", ".env.template"):
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    if name in _SENSITIVE_FILENAMES or name.startswith("id_rsa") or name.startswith("id_ed25519"):
        return True
    if path.suffix.lower() in _SENSITIVE_EXTENSIONS:
        return True
    return False


def _resolve_workspace_path(workspace: Path, rel_or_abs: str, *, allow_secrets: bool = False) -> Path:
    """Resolve a path, ensure it stays inside workspace, and block secret files by default."""
    root = workspace.resolve()
    candidate = Path(rel_or_abs)
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"Path '{rel_or_abs}' escapes workspace root '{root}'."
        ) from exc
    if not allow_secrets and _is_sensitive_path(resolved):
        raise PermissionError(
            f"Access to sensitive file '{rel_or_abs}' is blocked by default."
        )
    return resolved


def build_coding_tools(
    workspace: Path,
    *,
    shell_timeout_seconds: float = 60.0,
) -> list[Tool]:
    """Create the standard 5-tool coding toolkit bound to `workspace`."""
    ws = workspace.resolve()

    def _list_files(args: dict[str, Any]) -> str:
        rel_path = args.get("path", ".") or "."
        max_depth = int(args.get("max_depth", 3))
        target = _resolve_workspace_path(ws, rel_path)
        if not target.exists():
            return f"Error: path '{rel_path}' does not exist."
        if target.is_file():
            return str(target.relative_to(ws).as_posix())

        entries: list[str] = []
        base_depth = len(target.parts)
        for current_root, dirnames, filenames in os.walk(target):
            cur = Path(current_root)
            depth = len(cur.parts) - base_depth
            dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
            if depth >= max_depth:
                dirnames[:] = []
            for fname in sorted(filenames):
                full = cur / fname
                entries.append(full.relative_to(ws).as_posix())
                if len(entries) >= 300:
                    entries.append("... (truncated at 300 entries; pass a narrower path)")
                    return "\n".join(entries)
        return "\n".join(entries) if entries else "(empty directory)"

    def _read_file(args: dict[str, Any]) -> str:
        path_str = args.get("path", "")
        if not path_str:
            return "Error: 'path' is required."
        target = _resolve_workspace_path(ws, path_str)
        if not target.is_file():
            return f"Error: file '{path_str}' not found."

        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        start = max(1, int(args.get("start_line") or 1))
        end = min(total, int(args.get("end_line") or min(total, start + 249)))
        if start > total and total > 0:
            return f"Error: start_line {start} exceeds file length ({total} lines)."

        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
        header = f"# {target.relative_to(ws).as_posix()} (lines {start}-{end} of {total})"
        return header + "\n" + "\n".join(numbered)

    def _write_file(args: dict[str, Any]) -> str:
        path_str = args.get("path", "")
        content = args.get("content")
        if not path_str:
            return "Error: 'path' is required."
        if content is None:
            return "Error: 'content' is required."
        target = _resolve_workspace_path(ws, path_str)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
        line_count = len(str(content).splitlines())
        return f"Wrote {target.relative_to(ws).as_posix()} ({line_count} lines)."

    def _edit_file(args: dict[str, Any]) -> str:
        path_str = args.get("path", "")
        old_text = args.get("old_text")
        new_text = args.get("new_text")
        if not path_str:
            return "Error: 'path' is required."
        if not old_text:
            return "Error: 'old_text' must be a non-empty string."
        if new_text is None:
            return "Error: 'new_text' is required."

        target = _resolve_workspace_path(ws, path_str)
        if not target.is_file():
            return f"Error: file '{path_str}' not found."

        original = target.read_text(encoding="utf-8")
        occurrences = original.count(old_text)
        if occurrences == 0:
            return f"Error: 'old_text' not found in {path_str}."
        if occurrences > 1 and not args.get("replace_all", False):
            return (
                f"Error: 'old_text' matched {occurrences} times in {path_str}. "
                "Provide more surrounding context or set replace_all=true."
            )

        updated = (
            original.replace(old_text, new_text)
            if args.get("replace_all", False)
            else original.replace(old_text, new_text, 1)
        )
        target.write_text(updated, encoding="utf-8")
        replaced = occurrences if args.get("replace_all", False) else 1
        return f"Updated {target.relative_to(ws).as_posix()} ({replaced} replacement(s))."

    def _shell(args: dict[str, Any]) -> str:
        command = args.get("command", "").strip()
        if not command:
            return "Error: 'command' is required."
        timeout = float(args.get("timeout") or shell_timeout_seconds)

        if sys.platform == "win32":
            cmd_args = ["powershell", "-NoProfile", "-Command", command]
        else:
            cmd_args = ["sh", "-c", command]

        try:
            proc = subprocess.run(
                cmd_args,
                cwd=str(ws),
                env=_sanitized_shell_env(),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return f"Error: command timed out after {timeout:.0f}s."

        parts: list[str] = [f"exit_code: {proc.returncode}"]
        if proc.stdout.strip():
            parts.append("stdout:\n" + proc.stdout.rstrip())
        if proc.stderr.strip():
            parts.append("stderr:\n" + proc.stderr.rstrip())
        return "\n".join(parts)

    return [
        Tool(
            name="list_files",
            description="List files in the workspace (ignores .git, node_modules, .venv, __pycache__).",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative directory path (default '.')."},
                    "max_depth": {"type": "integer", "description": "Max traversal depth (default 3)."},
                },
            },
            run=_list_files,
            needs_approval=False,
        ),
        Tool(
            name="read_file",
            description="Read a text file from the workspace with line numbers.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to file."},
                    "start_line": {"type": "integer", "description": "1-based start line (default 1)."},
                    "end_line": {"type": "integer", "description": "1-based inclusive end line."},
                },
                "required": ["path"],
            },
            run=_read_file,
            needs_approval=False,
        ),
        Tool(
            name="write_file",
            description="Create or overwrite a file in the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to file."},
                    "content": {"type": "string", "description": "Full file contents to write."},
                },
                "required": ["path", "content"],
            },
            run=_write_file,
            needs_approval=True,
        ),
        Tool(
            name="edit_file",
            description="Replace an exact substring in an existing workspace file.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to file."},
                    "old_text": {"type": "string", "description": "Exact text to find."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                    "replace_all": {"type": "boolean", "description": "Replace all occurrences (default false)."},
                },
                "required": ["path", "old_text", "new_text"],
            },
            run=_edit_file,
            needs_approval=True,
        ),
        Tool(
            name="shell",
            description="Execute a shell command (PowerShell on Windows, sh on POSIX) in the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Command string to execute."},
                    "timeout": {"type": "number", "description": "Optional timeout in seconds."},
                },
                "required": ["command"],
            },
            run=_shell,
            needs_approval=True,
        ),
    ]
