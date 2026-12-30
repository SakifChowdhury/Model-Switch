"""
providers/base.py
-----------------
Abstract provider interface.

Every concrete provider adapter (OpenAI, Anthropic, Mistral, …) must subclass
`BaseProviderAdapter` and implement all abstract methods.  The router only
ever calls methods on this interface — it knows nothing about provider SDKs.

Design goals:
- One place to understand what "a provider" does.
- Normalised request/response types so the router is provider-agnostic.
- Providers normalise their own errors into the shared exception hierarchy.
- Health checks are lightweight (no full completion round-trip by default).
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from app.core.exceptions import ConfigurationError


# ─────────────────────────────────────────────────────────────────────────────
# Normalised data structures exchanged between provider and router
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(slots=True)
class NormalizedMessage:
    """A single chat turn, provider-agnostic (supports text, content parts, and tool calls)."""
    role: str          # "system" | "user" | "assistant" | "tool"
    content: str | list[dict[str, Any]] | None = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    def text_content(self) -> str:
        """Extract plain text from string or OpenAI-style list content."""
        if self.content is None:
            return ""
        if isinstance(self.content, str):
            return self.content
        parts: list[str] = []
        for item in self.content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)


@dataclass(slots=True)
class CompletionRequest:
    """
    Everything a provider needs to issue a chat/completion request.

    Built by the router from the caller's RouterRequest and forwarded
    unchanged to the chosen adapter.
    """
    messages: list[NormalizedMessage]
    model_id: str                     # Provider's own model identifier
    temperature: float | None = None
    max_tokens: int | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    stream: bool = False
    extra_params: dict[str, Any] = field(default_factory=dict)

    @property
    def model(self) -> str:
        """Alias for model_id to conform with normalized request schema."""
        return self.model_id


@dataclass(slots=True)
class TokenUsage:
    """Token counts as reported by the provider (None if unavailable)."""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(slots=True)
class CompletionResponse:
    """
    Normalised response from any provider adapter.

    The router reads these fields to build a RouterResponse and to record
    statistics — it never inspects raw provider payloads.
    """
    content: str
    model_id: str            # The model ID actually used (may differ from requested)
    provider: str            # Provider slug, e.g. "openai"
    finish_reason: str | None
    usage: TokenUsage
    latency_ms: float
    raw: dict[str, Any] = field(default_factory=dict)   # Full provider response for debugging
    success: bool = True
    error: str | None = None
    tool_calls: list[dict[str, Any]] | None = None

    @property
    def model(self) -> str:
        """Alias for model_id."""
        return self.model_id

    @property
    def generated_text(self) -> str:
        """Alias for content."""
        return self.content


@dataclass(slots=True)
class StreamChunk:
    """One incremental chunk yielded by `stream_complete`."""
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    finish_reason: str | None = None
    usage: TokenUsage | None = None
    model_id: str | None = None


@dataclass(slots=True)
class ProviderModelInfo:
    """Metadata about a model as reported by the provider's own API."""
    model_id: str
    display_name: str
    capabilities: list[str]
    context_window: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class HealthCheckResult:
    """Result of a lightweight provider health probe."""
    provider: str
    model_id: str
    healthy: bool
    latency_ms: float | None = None
    error: str | None = None
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# ─────────────────────────────────────────────────────────────────────────────
# Abstract adapter
# ─────────────────────────────────────────────────────────────────────────────

class BaseProviderAdapter(ABC):
    """
    Abstract base class that every provider adapter must implement.

    Subclasses should be stateless (or at most hold a shared httpx.AsyncClient)
    and must not store API keys as instance attributes beyond __init__.

    Instantiation pattern (enforced by the adapter registry):

        adapter = ConcreteAdapter(
            api_key_env_var="OPENAI_API_KEY",
            base_url=None,           # optional override
            extra_config={},         # optional adapter-specific config
        )
    """

    #: Set this in every subclass to the slug stored in Provider.adapter_type.
    adapter_type: str = ""

    def __init__(
        self,
        api_key_env_var: str,
        base_url: str | None = None,
        extra_config: dict[str, Any] | None = None,
    ) -> None:
        self._api_key_env_var = api_key_env_var
        self._base_url = base_url
        self._extra_config: dict[str, Any] = extra_config or {}

    # ── API key retrieval ─────────────────────────────────────────────────

    def _get_api_key(self) -> str:
        """
        Read the API key from the environment at call time.

        Raises ConfigurationError if the variable is not set.
        Never caches the key so that runtime env changes are respected.
        """
        key = os.environ.get(self._api_key_env_var)
        if not key:
            raise ConfigurationError(
                f"Environment variable '{self._api_key_env_var}' is not set "
                f"or is empty.  Required for provider adapter '{self.adapter_type}'."
            )
        return key

    # ── Required interface ────────────────────────────────────────────────

    @abstractmethod
    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        """
        Send a chat/completion request and return a normalised response.

        Must raise a subclass of ProviderError on failure — never propagate
        raw provider SDK exceptions beyond this method.
        """

    @abstractmethod
    async def health_check(self, model_id: str) -> HealthCheckResult:
        """
        Perform a lightweight check that the provider + model are reachable.

        Implementations should prefer a cheap API call (e.g. list models,
        tokenise a short string) over a full completion round-trip.
        """

    @abstractmethod
    async def list_models(self) -> list[ProviderModelInfo]:
        """
        Return the models available from this provider.

        Used by the Model Registry to populate or sync model metadata.
        """

    # ── Optional hooks ────────────────────────────────────────────────────

    async def stream_complete(self, request: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """
        Stream completion chunks. Default implementation falls back to `complete()`
        and yields a single content/tool_calls chunk followed by finish_reason.
        """
        resp = await self.complete(request)
        if resp.content or resp.tool_calls:
            yield StreamChunk(
                content=resp.content or None,
                tool_calls=resp.tool_calls,
                model_id=resp.model_id,
            )
        yield StreamChunk(
            finish_reason=resp.finish_reason or ("tool_calls" if resp.tool_calls else "stop"),
            usage=resp.usage,
            model_id=resp.model_id,
        )

    async def close(self) -> None:
        """
        Release any persistent resources (e.g. httpx.AsyncClient).

        Called during application shutdown.  Default implementation is a no-op.
        """

    # ── Helpers ───────────────────────────────────────────────────────────

    @property
    def provider_name(self) -> str:
        """Human-readable alias; defaults to adapter_type."""
        return self.adapter_type

    def __repr__(self) -> str:
        return (
            f"<{type(self).__name__} "
            f"adapter_type={self.adapter_type!r} "
            f"key_env={self._api_key_env_var!r}>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Adapter registry
# ─────────────────────────────────────────────────────────────────────────────

class AdapterRegistry:
    """
    Central map from adapter_type slug → adapter class.

    Provider adapters self-register by calling `AdapterRegistry.register()`.
    The ModelRouter uses `AdapterRegistry.build()` to instantiate adapters
    from database Provider rows at runtime.

    Example (in a provider module)::

        @AdapterRegistry.register
        class OpenAIAdapter(BaseProviderAdapter):
            adapter_type = "openai"
            ...
    """

    _registry: dict[str, type[BaseProviderAdapter]] = {}

    @classmethod
    def register(
        cls, adapter_cls: type[BaseProviderAdapter]
    ) -> type[BaseProviderAdapter]:
        """Decorator that registers an adapter class."""
        if not adapter_cls.adapter_type:
            raise ValueError(
                f"{adapter_cls.__name__} must define a non-empty `adapter_type` class attribute."
            )
        cls._registry[adapter_cls.adapter_type] = adapter_cls
        return adapter_cls

    @classmethod
    def build(
        cls,
        adapter_type: str,
        api_key_env_var: str,
        base_url: str | None = None,
        extra_config: dict[str, Any] | None = None,
    ) -> BaseProviderAdapter:
        """Instantiate an adapter by its type slug."""
        adapter_cls = cls._registry.get(adapter_type)
        if adapter_cls is None:
            known = ", ".join(sorted(cls._registry.keys())) or "(none registered)"
            raise ConfigurationError(
                f"No adapter registered for type '{adapter_type}'. "
                f"Known types: {known}."
            )
        return adapter_cls(
            api_key_env_var=api_key_env_var,
            base_url=base_url,
            extra_config=extra_config,
        )

    @classmethod
    def available_types(cls) -> list[str]:
        """Return sorted list of registered adapter type slugs."""
        return sorted(cls._registry.keys())
