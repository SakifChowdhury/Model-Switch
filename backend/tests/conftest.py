"""
tests/conftest.py
------------------
Pytest configuration and global fixtures.
"""

from __future__ import annotations

from typing import Generator

import pytest

from app.providers.base import AdapterRegistry


@pytest.fixture(autouse=True)
def isolate_adapter_registry() -> Generator[None, None, None]:
    """
    Ensure tests do not permanently pollute the process-wide AdapterRegistry.

    Snapshots the registry before every test and restores it during teardown.
    """
    saved_registry = dict(AdapterRegistry._registry)
    try:
        yield
    finally:
        AdapterRegistry._registry = saved_registry
