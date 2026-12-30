"""Register all built-in provider adapters on import."""

from app.providers import google, groq, mock, ninerouter, openrouter  # noqa: F401

__all__ = ["google", "groq", "mock", "ninerouter", "openrouter"]
