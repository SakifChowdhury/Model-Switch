"""
harness/tools.py
----------------
Minimal tool abstraction and registry.

Each Tool defines its OpenAI-compatible JSON schema, whether it requires
user approval before running, and a Python callable that returns a string.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable


ToolHandler = Callable[[dict[str, Any]], str]


@dataclass(frozen=True)
class Tool:
    """One capability exposed to the model."""

    name: str
    description: str
    parameters: dict[str, Any]
    run: ToolHandler
    needs_approval: bool = False

    def to_openai_schema(self) -> dict[str, Any]:
        """Serialize to OpenAI Chat Completions `tools` format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Lookup & dispatch container for tools."""

    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for t in tools or []:
            self.register(t)

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    def validate_arguments(
        self, name: str, raw_arguments: str | dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Parse and validate tool arguments against required schema fields."""
        tool = self.get(name)
        if tool is None:
            known = ", ".join(self.names()) or "(none)"
            return None, f"Error: unknown tool '{name}'. Available tools: {known}."

        if isinstance(raw_arguments, str):
            try:
                args = json.loads(raw_arguments) if raw_arguments.strip() else {}
            except json.JSONDecodeError as exc:
                return None, f"Error: invalid JSON arguments for '{name}': {exc}"
        elif isinstance(raw_arguments, dict):
            args = raw_arguments
        else:
            return None, f"Error: arguments for '{name}' must be a JSON object."

        if not isinstance(args, dict):
            return None, f"Error: arguments for '{name}' must decode to a JSON object."

        required = tool.parameters.get("required") or []
        missing = [
            req for req in required if req not in args or args[req] is None or args[req] == ""
        ]
        if missing:
            return (
                None,
                f"Error: missing required argument(s) for '{name}': {', '.join(missing)}.",
            )
        return args, None

    def execute(self, name: str, raw_arguments: str | dict[str, Any]) -> str:
        """Validate arguments and execute the named tool, returning a string result."""
        args, err = self.validate_arguments(name, raw_arguments)
        if err is not None:
            return err
        tool = self.get(name)
        assert tool is not None and args is not None
        try:
            result = tool.run(args)
            return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return f"Error executing '{name}': {type(exc).__name__}: {exc}"
