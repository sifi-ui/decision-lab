"""Helpers shared by the G1 (run) and G2 (resume) golden tests.

Seeds a minimal decision-pack, runs the real CLI in a subprocess, and reads back
what the session wrote so tests can compare it with the TLA+ spec.
"""
import json
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from golden import tlc

REPO: Path = Path(__file__).resolve().parents[3]
SPEC_TLA: Path = REPO / "golden" / "specs" / "session" / "Session.tla"
SPEC_CFG: Path = REPO / "golden" / "specs" / "session" / "Session.cfg"
MODEL: str = "opencode/big-pickle"


@lru_cache(maxsize=1)
def spec_transitions() -> frozenset[tuple[str, str]]:
    """The status transitions TLC finds in the session spec's reachable state graph."""
    return frozenset(tlc.transitions(SPEC_TLA, SPEC_CFG, "status"))


def seed_dpack(root: Path, name: str = "seeded", hooks: dict[str, Any] | None = None) -> Path:
    """
    Write a minimal valid decision-pack under ``root``.

    Parameters
    ----------
    root : Path
        Directory to create the pack in.
    name : str
        Decision-pack name.
    hooks : dict[str, Any] | None
        Optional ``hooks`` block for config.yaml.

    Returns
    -------
    Path
        The decision-pack directory.
    """
    pack: Path = root / f"pack-{name}"
    (pack / "docker").mkdir(parents=True)
    (pack / "opencode" / "agents").mkdir(parents=True)
    (pack / "docker" / "Dockerfile").write_text("FROM python:3.12-slim\n")
    (pack / "docker" / "requirements.txt").write_text("pandas\n")
    (pack / "opencode" / "agents" / "orchestrator.md").write_text("---\nmode: primary\n---\nAnalyse the data.\n")
    (pack / "say_hi.sh").write_text("#!/bin/bash\necho hi\n")
    config: dict[str, Any] = {"name": name, "description": "seeded golden pack",
                              "docker_image_name": f"dlab-{name.lower()}", "default_model": MODEL}
    if hooks is not None:
        config["hooks"] = hooks
    (pack / "config.yaml").write_text(yaml.safe_dump(config))
    (pack / ".env").write_text("OPENCODE_API_KEY=fake-key\n")
    return pack


def seed_data(root: Path) -> Path:
    """Write a small CSV data file and return its path."""
    data: Path = root / "sales.csv"
    data.write_text("week,sales\n1,10\n2,12\n")
    return data


def cli_env(home: Path, scenario: str | None = None) -> dict[str, str]:
    """Environment for a CLI subprocess: current PATH (with the fake), this checkout, a private HOME."""
    env: dict[str, str] = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    env["HOME"] = str(home)
    env.pop("FAKE_OPENCODE_SCENARIO", None)
    if scenario is not None:
        env["FAKE_OPENCODE_SCENARIO"] = scenario
    return env


def run_cli(args: list[str], home: Path, scenario: str | None = None, stdin: str = "",
            timeout: float = 60) -> subprocess.CompletedProcess[str]:
    """Run ``python -m dlab.cli <args>`` from the repo root and wait for it."""
    return subprocess.run([sys.executable, "-m", "dlab.cli", *args], cwd=REPO, env=cli_env(home, scenario),
                          input=stdin, capture_output=True, text=True, timeout=timeout)


def start_cli(args: list[str], home: Path, scenario: str | None = None) -> subprocess.Popen[str]:
    """Start ``python -m dlab.cli <args>`` in its own process group without waiting."""
    return subprocess.Popen([sys.executable, "-m", "dlab.cli", *args], cwd=REPO, env=cli_env(home, scenario),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)


def read_state(work_dir: Path) -> dict[str, Any]:
    """The work directory's .state.json."""
    return json.loads((work_dir / ".state.json").read_text())


def statuses(work_dir: Path) -> list[str]:
    """The recorded status history, oldest first."""
    return [entry["status"] for entry in read_state(work_dir)["history"]]


def history_pairs(work_dir: Path) -> set[tuple[str, str]]:
    """Consecutive (before, after) status pairs actually written to .state.json."""
    seq: list[str] = statuses(work_dir)
    return set(zip(seq, seq[1:], strict=False))


def calls(record: Path) -> list[dict[str, Any]]:
    """Every call the fake opencode recorded."""
    return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
