"""
core/security.py
----------------
Authentication and input-safety guards for the Model Switcher API:
  - Bearer ROUTER_API_KEY required on chat & read endpoints when configured.
  - Separate ADMIN_API_KEY required on provider/model mutations.
  - Allowlist checks for `api_key_env_var` and `base_url` to prevent secret
    exfiltration and SSRF.
"""

from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status

ALLOWED_API_KEY_ENV_VARS: frozenset[str] = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "MISTRAL_API_KEY",
        "COHERE_API_KEY",
        "GROQ_API_KEY",
        "TOGETHER_API_KEY",
        "OPENROUTER_API_KEY",
        "NINEROUTER_API_KEY",
        "OLLAMA_API_KEY",
        "MOCK_API_KEY",
        "MOCK_KEY_OK",
    }
)

ALLOWED_BASE_URL_HOSTS: frozenset[str] = frozenset(
    {
        "api.groq.com",
        "generativelanguage.googleapis.com",
        "openrouter.ai",
        "api.openai.com",
        "api.anthropic.com",
        "api.mistral.ai",
        "api.together.xyz",
        "localhost",
        "127.0.0.1",
    }
)


def _extract_bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    token = auth[7:].strip()
    return token or None


def _matches(provided: str | None, expected: str | None) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)


def _get_keys() -> tuple[str | None, str | None]:
    router_key = os.environ.get("ROUTER_API_KEY") or None
    admin_key = os.environ.get("ADMIN_API_KEY") or None
    return router_key, admin_key


async def require_router_auth(request: Request) -> None:
    """Require a valid ROUTER_API_KEY (or ADMIN_API_KEY) when auth is enabled."""
    router_key, admin_key = _get_keys()
    if not router_key and not admin_key:
        # Local dev / unit-test mode without keys configured.
        return

    token = _extract_bearer(request)
    if _matches(token, router_key) or _matches(token, admin_key):
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing Bearer API key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_admin_auth(request: Request) -> None:
    """Require ADMIN_API_KEY for provider/model mutations when auth is enabled."""
    router_key, admin_key = _get_keys()
    if not router_key and not admin_key:
        return

    token = _extract_bearer(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if admin_key and _matches(token, admin_key):
        return

    if router_key and _matches(token, router_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin API key required for provider/model mutations.",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid Bearer API key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def validate_api_key_env_var(env_var: str) -> None:
    """Ensure `api_key_env_var` is in the permitted provider-key allowlist."""
    if env_var in ALLOWED_API_KEY_ENV_VARS:
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            f"api_key_env_var '{env_var}' is not permitted. "
            f"Allowed values: {sorted(ALLOWED_API_KEY_ENV_VARS)}"
        ),
    )


def validate_base_url(base_url: str | None) -> None:
    """Validate optional custom base_url against scheme and host allowlists (blocks SSRF)."""
    if not base_url:
        return
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    scheme = (parsed.scheme or "").lower()

    extra_hosts_raw = os.environ.get("ALLOWED_BASE_URL_HOSTS", "")
    extra_hosts = {h.strip().lower() for h in extra_hosts_raw.split(",") if h.strip()}
    allowed_hosts = ALLOWED_BASE_URL_HOSTS | extra_hosts

    if host not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"base_url host '{host}' is not in the allowed provider host list.",
        )

    is_local = host in ("localhost", "127.0.0.1")
    if scheme != "https" and not (is_local and scheme == "http"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="base_url must use https (http is only allowed for localhost/127.0.0.1).",
        )
