import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Every test gets its own empty data folder (never touches the real one)."""
    monkeypatch.setenv("FRAMETRIGGER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FRAMETRIGGER_LEGACY_HOME", str(tmp_path / "legacy"))
    yield
