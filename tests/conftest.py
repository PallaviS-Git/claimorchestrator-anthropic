"""Ensure project root is on sys.path for imports."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Fast offline tool tests without HTTP to localhost:8001
os.environ.setdefault("USE_MOCK_APIS", "true")
os.environ.setdefault("USE_MOCK_AGENTS", "true")


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    from config.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
