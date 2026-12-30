"""
router/selector.py
------------------
Deterministic model selection and fallback logic.

This module contains only pure routing algorithms — no database writes, no
provider calls.  The ModelRouter (router/engine.py) orchestrates everything;
the selector just answers "given this list of candidates, which one goes
first?"

Current strategy: Priority + Health scoring
───────────────────────────────────────────
1. Filter to models that are enabled and support the requested capability.
2. Remove models whose circuit breaker is currently open.
3. Sort by (priority ASC, consecutive_failures ASC, avg_latency_ms ASC).
4. Return the ranked list — the caller iterates it until one succeeds.

This is intentionally simple and deterministic.  A scoring function is
exposed so future strategies (weighted random, least-loaded, etc.) can be
swapped in without changing the router engine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Candidate DTO
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ModelCandidate:
    """
    Lightweight, immutable view of a model used during selection.

    The router builds these from ORM rows and passes them to the selector so
    that selection logic never touches the database directly.
    """

    # Internal UUID from the models table.
    id: str

    # Provider's canonical model string (e.g. "gpt-4o", "claude-3-5-sonnet-20241022").
    model_id: str

    # Human-readable name for logging.
    display_name: str

    # Slug of the provider adapter.
    provider_name: str

    # List of capability strings (e.g. ["chat", "function_calling"]).
    capabilities: list[str]

    # Routing priority — lower is tried first.
    priority: int

    # Whether the model is administratively enabled.
    is_enabled: bool

    # Current health status string.
    health_status: str

    # If set and in the future, the model is circuit-open.
    circuit_open_until: datetime | None

    # Number of consecutive failures (used as a tie-breaker).
    consecutive_failures: int

    # Average latency in ms over recent successful requests.
    avg_latency_ms: float | None

    # If set and in the future, the model is resting due to a 429 retry-after.
    rate_limited_until: datetime | None = None

    # If set and in the future, the entire provider is resting (account-wide 429).
    provider_rate_limited_until: datetime | None = None

    # Measured tool-calling reliability score (0.0–1.0) from benchmark suite.
    tool_call_score: float | None = None

    def is_circuit_open(self) -> bool:
        """Return True if this model is currently in the circuit-open state."""
        if self.circuit_open_until is None:
            return False
        until = self.circuit_open_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < until

    def is_rate_limited(self) -> bool:
        """Return True if this model or its provider is currently resting after a 429."""
        now = datetime.now(timezone.utc)
        for dt in (self.rate_limited_until, self.provider_rate_limited_until):
            if dt is None:
                continue
            until = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            if now < until:
                return True
        return False

    def supports_tools(self) -> bool:
        caps = {cap.strip().lower() for cap in self.capabilities}
        return "tools" in caps or "function_calling" in caps

    def effective_latency(self) -> float:
        """Latency used for sorting — unknown latency sorts after known values."""
        return self.avg_latency_ms if self.avg_latency_ms is not None else float("inf")


# ─────────────────────────────────────────────────────────────────────────────
# Selection filter + scorer
# ─────────────────────────────────────────────────────────────────────────────

def extract_required_capabilities(
    capability: str | None = None,
    required_capabilities: list[str] | None = None,
    requirements: dict[str, bool] | None = None,
) -> list[str]:
    """
    Extract a normalized list of required capabilities from:
    - a single capability string (e.g. "chat")
    - an explicit list of capability strings (e.g. ["coding", "reasoning"])
    - a boolean requirements mapping (e.g. {"coding": True, "reasoning": True, "vision": False})
    """
    needed: set[str] = set()
    if requirements:
        for cap, is_required in requirements.items():
            if is_required:
                needed.add(cap.strip().lower())
    if required_capabilities:
        for cap in required_capabilities:
            if cap:
                needed.add(cap.strip().lower())
    if not needed and capability:
        needed.add(capability.strip().lower())
    return sorted(needed)


def filter_eligible(
    candidates: list[ModelCandidate],
    capability: str | None = None,
    *,
    required_capabilities: list[str] | None = None,
    requirements: dict[str, bool] | None = None,
    preferred_provider: str | None = None,
    preferred_model_id: str | None = None,
    require_tools: bool = False,
    strict_model: bool = False,
) -> list[ModelCandidate]:
    """
    Return the subset of candidates that may be tried for this request.

    Eliminates:
    - Disabled models.
    - Models that do not match preferred_model_id when strict_model=True.
    - Models that do not support tools when require_tools=True.
    - Models that do not support ALL required capabilities.
    - Models with an open circuit breaker or active rate-limit rest window.
    """
    needed_caps = extract_required_capabilities(
        capability=capability,
        required_capabilities=required_capabilities,
        requirements=requirements,
    )
    eligible: list[ModelCandidate] = []
    for c in candidates:
        if not c.is_enabled:
            logger.debug("Skipping %s: disabled.", c.display_name)
            continue

        if strict_model and preferred_model_id and c.model_id != preferred_model_id:
            continue

        if require_tools and not c.supports_tools():
            logger.debug("Skipping %s: does not support tools.", c.display_name)
            continue

        if needed_caps:
            candidate_caps = {cap.strip().lower() for cap in c.capabilities}
            missing = [cap for cap in needed_caps if cap not in candidate_caps]
            if missing:
                logger.debug(
                    "Skipping %s: missing required capabilities %s.",
                    c.display_name,
                    missing,
                )
                continue

        if c.is_circuit_open():
            logger.debug(
                "Skipping %s: circuit open until %s.",
                c.display_name,
                c.circuit_open_until,
            )
            continue
        if c.is_rate_limited():
            logger.debug(
                "Skipping %s: rate-limited until %s.",
                c.display_name,
                c.rate_limited_until,
            )
            continue
        eligible.append(c)

    return eligible


def _sort_key(
    c: ModelCandidate,
    preferred_provider: str | None,
    preferred_model_id: str | None,
    prefer_tools: bool = False,
) -> tuple[Any, ...]:
    """
    Build a tuple used as the sort key for a candidate.

    Sort dimensions (ascending = better):
    1. Preferred model pin (0 = preferred, 1 = not)
    2. Preferred provider pin (0 = preferred, 1 = not)
    3. Measured tool-call score (when prefer_tools=True; higher score = better)
    4. Priority (lower = higher priority)
    5. Consecutive failures (fewer = better)
    6. Average latency (lower = better; inf if unknown)
    """
    is_preferred_model = not (
        preferred_model_id and c.model_id == preferred_model_id
    )
    is_preferred_provider = not (
        preferred_provider and c.provider_name == preferred_provider
    )
    tool_rank = -(c.tool_call_score if c.tool_call_score is not None else -1.0) if prefer_tools else 0.0
    return (
        int(is_preferred_model),
        int(is_preferred_provider),
        tool_rank,
        c.priority,
        c.consecutive_failures,
        c.effective_latency(),
    )


def rank_candidates(
    candidates: list[ModelCandidate],
    *,
    preferred_provider: str | None = None,
    preferred_model_id: str | None = None,
    prefer_tools: bool = False,
) -> list[ModelCandidate]:
    """
    Return *eligible* candidates sorted by routing priority (best first).

    This is the main entry point used by the router engine.
    """
    return sorted(
        candidates,
        key=lambda c: _sort_key(c, preferred_provider, preferred_model_id, prefer_tools=prefer_tools),
    )


def select_model(
    candidates: list[ModelCandidate],
    capability: str | None = None,
    *,
    required_capabilities: list[str] | None = None,
    requirements: dict[str, bool] | None = None,
    preferred_provider: str | None = None,
    preferred_model_id: str | None = None,
    prefer_tools: bool = False,
    require_tools: bool = False,
    strict_model: bool = False,
) -> list[ModelCandidate]:
    """
    High-level selector: filter + rank in one call.

    Supports capability-based matching via single capability, requirements dict,
    or required_capabilities list, explicit/strict model selection, tool-support
    enforcement, and evidence-based tool-call ranking.
    """
    eligible = filter_eligible(
        candidates,
        capability=capability,
        required_capabilities=required_capabilities,
        requirements=requirements,
        preferred_provider=preferred_provider,
        preferred_model_id=preferred_model_id,
        require_tools=require_tools,
        strict_model=strict_model,
    )
    ranked = rank_candidates(
        eligible,
        preferred_provider=preferred_provider,
        preferred_model_id=preferred_model_id,
        prefer_tools=prefer_tools,
    )

    logger.debug(
        "select_model: capability=%r requirements=%r -> %d eligible candidates: %s",
        capability,
        requirements,
        len(ranked),
        [f"{c.provider_name}/{c.model_id}" for c in ranked],
    )

    return ranked
