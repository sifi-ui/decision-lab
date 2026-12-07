"""Shared fixtures for golden path tests."""
import os
from pathlib import Path

import pytest

FAKES: Path = Path(__file__).resolve().parent / "fakes"


@pytest.fixture
def fake_opencode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the scripted fake ``opencode`` first on PATH; return the JSONL file recording each call."""
    record: Path = tmp_path / "opencode-calls.jsonl"
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_OPENCODE_RECORD", str(record))
    monkeypatch.delenv("FAKE_OPENCODE_SCENARIO", raising=False)
    return record
