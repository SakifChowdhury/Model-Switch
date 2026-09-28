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

    def is_circuit_open(self) -> bool:
        """Return True if this model is currently in the circuit-open state."""
        if self.circuit_open_until is None:
            return False
        return datetime.now(timezone.utc) < self.circuit_open_until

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
) -> list[ModelCandidate]:
    """
    Return the subset of candidates that may be tried for this request.

    Eliminates:
    - Disabled models.
    - Models that do not support ALL required capabilities.
    - Models with an open circuit breaker.

    Preferred provider/model are NOT used here; they influence sorting only.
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
        eligible.append(c)

    return eligible


def _sort_key(
    c: ModelCandidate,
    preferred_provider: str | None,
    preferred_model_id: str | None,
) -> tuple[Any, ...]:
    """
    Build a tuple used as the sort key for a candidate.

    Sort dimensions (ascending = better):
    1. Preferred model pin (0 = preferred, 1 = not)
    2. Preferred provider pin (0 = preferred, 1 = not)
    3. Priority (lower = higher priority)
    4. Consecutive failures (fewer = better)
    5. Average latency (lower = better; inf if unknown)
    """
    is_preferred_model = not (
        preferred_model_id and c.model_id == preferred_model_id
    )
    is_preferred_provider = not (
        preferred_provider and c.provider_name == preferred_provider
    )
    return (
        int(is_preferred_model),
        int(is_preferred_provider),
        c.priority,
        c.consecutive_failures,
        c.effective_latency(),
    )


def rank_candidates(
    candidates: list[ModelCandidate],
    *,
    preferred_provider: str | None = None,
    preferred_model_id: str | None = None,
) -> list[ModelCandidate]:
    """
    Return *eligible* candidates sorted by routing priority (best first).

    This is the main entry point used by the router engine.
    """
    return sorted(
        candidates,
        key=lambda c: _sort_key(c, preferred_provider, preferred_model_id),
    )


def select_model(
    candidates: list[ModelCandidate],
    capability: str | None = None,
    *,
    required_capabilities: list[str] | None = None,
    requirements: dict[str, bool] | None = None,
    preferred_provider: str | None = None,
    preferred_model_id: str | None = None,
) -> list[ModelCandidate]:
    """
    High-level selector: filter + rank in one call.

    Supports capability-based matching via single capability, requirements dict,
    or required_capabilities list, as well as explicit model preferences.

    Returns an ordered list of candidates to try (best first).  An empty
    list means no eligible model is available.
    """
    eligible = filter_eligible(
        candidates,
        capability=capability,
        required_capabilities=required_capabilities,
        requirements=requirements,
        preferred_provider=preferred_provider,
        preferred_model_id=preferred_model_id,
    )
    ranked = rank_candidates(
        eligible,
        preferred_provider=preferred_provider,
        preferred_model_id=preferred_model_id,
    )

    logger.debug(
        "select_model: capability=%r requirements=%r -> %d eligible candidates: %s",
        capability,
        requirements,
        len(ranked),
        [f"{c.provider_name}/{c.model_id}" for c in ranked],
    )

    return ranked
