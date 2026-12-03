"""Shared test setup: make the repo root importable so `scripts.*` resolves."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest


@pytest.fixture
def kernel():
    """Marker + guard: kernel-launching tests need a working ipykernel."""
    try:
        import ipykernel  # noqa: F401
    except ImportError:
        pytest.skip("ipykernel not installed")
    yield
