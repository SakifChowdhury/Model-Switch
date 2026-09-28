"""
tests/test_selector.py
----------------------
Unit tests for the model selection and filtering logic in router/selector.py.

These tests are fully isolated — no database, no provider calls.
They exercise every filter condition and ranking dimension.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.router.selector import ModelCandidate, filter_eligible, rank_candidates, select_model


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

def _make_candidate(
    *,
    id: str = "m1",
    model_id: str = "gpt-4o",
    display_name: str = "GPT-4o",
    provider_name: str = "openai",
    capabilities: list[str] | None = None,
    priority: int = 10,
    is_enabled: bool = True,
    health_status: str = "healthy",
    circuit_open_until: datetime | None = None,
    consecutive_failures: int = 0,
    avg_latency_ms: float | None = None,
) -> ModelCandidate:
    return ModelCandidate(
        id=id,
        model_id=model_id,
        display_name=display_name,
        provider_name=provider_name,
        capabilities=capabilities or ["chat"],
        priority=priority,
        is_enabled=is_enabled,
        health_status=health_status,
        circuit_open_until=circuit_open_until,
        consecutive_failures=consecutive_failures,
        avg_latency_ms=avg_latency_ms,
    )


FUTURE = datetime.now(timezone.utc) + timedelta(hours=1)
PAST = datetime.now(timezone.utc) - timedelta(hours=1)


# ─────────────────────────────────────────────────────────────────────────────
# filter_eligible tests
# ─────────────────────────────────────────────────────────────────────────────

class TestFilterEligible:
    def test_disabled_model_excluded(self):
        c = _make_candidate(is_enabled=False)
        assert filter_eligible([c], "chat") == []

    def test_missing_capability_excluded(self):
        c = _make_candidate(capabilities=["chat"])
        assert filter_eligible([c], "vision") == []

    def test_circuit_open_excluded(self):
        c = _make_candidate(circuit_open_until=FUTURE)
        assert filter_eligible([c], "chat") == []

    def test_expired_circuit_included(self):
        c = _make_candidate(circuit_open_until=PAST)
        assert filter_eligible([c], "chat") == [c]

    def test_no_circuit_included(self):
        c = _make_candidate(circuit_open_until=None)
        assert filter_eligible([c], "chat") == [c]

    def test_multiple_candidates_filtered_correctly(self):
        enabled_chat = _make_candidate(id="a", capabilities=["chat"])
        disabled = _make_candidate(id="b", is_enabled=False, capabilities=["chat"])
        no_capability = _make_candidate(id="c", capabilities=["vision"])
        circuit_open = _make_candidate(id="d", capabilities=["chat"], circuit_open_until=FUTURE)

        result = filter_eligible(
            [enabled_chat, disabled, no_capability, circuit_open], "chat"
        )
        assert result == [enabled_chat]

    def test_empty_capability_filter_passes_all_enabled(self):
        c = _make_candidate(capabilities=["chat", "vision"])
        # Empty string capability — no capability filtering applied.
        result = filter_eligible([c], "")
        assert result == [c]


# ─────────────────────────────────────────────────────────────────────────────
# rank_candidates tests
# ─────────────────────────────────────────────────────────────────────────────

class TestRankCandidates:
    def test_lower_priority_first(self):
        high = _make_candidate(id="a", priority=1)
        low = _make_candidate(id="b", priority=20)
        result = rank_candidates([low, high])
        assert result[0].id == "a"

    def test_fewer_failures_first_when_same_priority(self):
        clean = _make_candidate(id="a", priority=10, consecutive_failures=0)
        dirty = _make_candidate(id="b", priority=10, consecutive_failures=5)
        result = rank_candidates([dirty, clean])
        assert result[0].id == "a"

    def test_lower_latency_first_when_same_priority_and_failures(self):
        fast = _make_candidate(id="a", priority=10, avg_latency_ms=100.0)
        slow = _make_candidate(id="b", priority=10, avg_latency_ms=500.0)
        result = rank_candidates([slow, fast])
        assert result[0].id == "a"

    def test_unknown_latency_sorts_last(self):
        known = _make_candidate(id="a", avg_latency_ms=200.0)
        unknown = _make_candidate(id="b", avg_latency_ms=None)
        result = rank_candidates([unknown, known])
        assert result[0].id == "a"

    def test_preferred_model_sorts_first(self):
        preferred = _make_candidate(id="a", model_id="claude-3-5-sonnet", provider_name="anthropic", priority=20)
        regular = _make_candidate(id="b", model_id="gpt-4o", provider_name="openai", priority=1)
        result = rank_candidates(
            [regular, preferred],
            preferred_model_id="claude-3-5-sonnet",
            preferred_provider="anthropic",
        )
        assert result[0].id == "a"

    def test_preferred_provider_sorts_before_non_preferred(self):
        preferred = _make_candidate(id="a", provider_name="anthropic", priority=20)
        regular = _make_candidate(id="b", provider_name="openai", priority=5)
        result = rank_candidates([regular, preferred], preferred_provider="anthropic")
        assert result[0].id == "a"


# ─────────────────────────────────────────────────────────────────────────────
# select_model integration tests
# ─────────────────────────────────────────────────────────────────────────────

class TestSelectModel:
    def test_returns_empty_when_no_eligible(self):
        c = _make_candidate(is_enabled=False)
        assert select_model([c], "chat") == []

    def test_returns_ranked_eligible_only(self):
        good = _make_candidate(id="a", priority=5)
        bad = _make_candidate(id="b", is_enabled=False)
        result = select_model([good, bad], "chat")
        assert len(result) == 1
        assert result[0].id == "a"

    def test_full_pipeline(self):
        c1 = _make_candidate(id="a", priority=10, avg_latency_ms=200.0, capabilities=["chat"])
        c2 = _make_candidate(id="b", priority=5, avg_latency_ms=300.0, capabilities=["chat"])
        c3 = _make_candidate(id="c", capabilities=["vision"])  # wrong capability
        c4 = _make_candidate(id="d", is_enabled=False)
        result = select_model([c1, c2, c3, c4], "chat")
        assert [r.id for r in result] == ["b", "a"]
