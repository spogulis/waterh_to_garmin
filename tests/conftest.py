import os
import sys
import tempfile
from pathlib import Path

import pytest

# Never touch the real token store: point it at a throwaway folder before the
# modules under test read it at import time.
os.environ["GARMIN_TOKENSTORE"] = tempfile.mkdtemp(prefix="w2g-test-")
os.environ.setdefault("WATERH_TZ", "Europe/Riga")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Fresh, empty bottle-sip database and sync state for each test."""
    import bottle
    import waterh_to_garmin as w2g
    monkeypatch.setattr(bottle, "DB_PATH", tmp_path / "bottle_sips.db")
    monkeypatch.setattr(w2g, "STATE_PATH", tmp_path / "sync_state.json")
    return bottle
