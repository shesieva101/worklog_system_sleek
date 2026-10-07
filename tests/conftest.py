"""Shared fixtures for the worklog test-suite."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(scope="session")
def cfg():
    """The real config, so tests exercise the aliases the app actually uses."""
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
