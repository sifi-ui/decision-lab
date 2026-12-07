"""G7 end to end: run the real lab CLI and renderer as subprocesses on the shipped benchmark data.

Checks the recorded run history against the TLC transition set, monotone acceptance,
score bounds, and that report.html is well-formed and inert even when result.json
carries hostile ids.
"""
import json
from itertools import pairwise
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from futurepath_lib import lab

pytestmark = [pytest.mark.golden("G7"), pytest.mark.requires("java")]

DOCKER: Path = Path(lab.__file__).resolve().parent.parent
PAYLOAD: str = '"><script>alert(1)</script><img src=x onerror=alert(1)>'


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    """Run ``python -m <args>`` with the lab importable, as the Docker image does."""
    env: dict[str, str] = {"PYTHONPATH": str(DOCKER), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run([sys.executable, "-m", *args], env=env, capture_output=True, text=True,
                          check=True, timeout=120)


def scores(result: dict) -> list[float]:
    """Every score and coverage figure in a result."""
    found: list[float] = []
    for key in ("baseline", "final"):
        found += [result[key]["score"], result[key]["coverage"]]
    for part in result["validation"].values():
        found += [part["score"], part["coverage"]] + [c["coverage"] for c in part["per_case"].values()]
    for log in (result["log_train"], result["log_final"]):
        found += [s[k] for s in log for k in ("score", "dev", "holdout")]
    return found


@pytest.fixture(scope="module")
def run_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One real CLI run plus render on the shipped benchmark data."""
    out: Path = tmp_path_factory.mktemp("lab") / "out"
    res = cli("futurepath_lib.lab", "run", "--out", str(out))
    assert "wrote" in res.stdout
    cli("futurepath_lib.render_html", str(out))
    return out


def test_outputs_exist(run_dir: Path) -> None:
    for name in ("result.json", "framework.md", "report.html"):
        assert (run_dir / name).stat().st_size > 0


def test_recorded_history_follows_tlc(run_dir: Path, tlc_transitions: set[tuple[str, str]]) -> None:
    result: dict = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    for key in ("log_train", "log_final"):
        hist: list[str] = lab.run_history(result[key])
        assert hist[0] == "start" and hist[-1] == "done"
        pairs: set[tuple[str, str]] = set(pairwise(hist))
        assert pairs <= tlc_transitions, pairs - tlc_transitions
        assert "accepted" in hist


def test_acceptance_is_monotone(run_dir: Path) -> None:
    result: dict = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    for key in ("log_train", "log_final"):
        dev, hold = result[key][0]["dev"], result[key][0]["holdout"]
        for s in result[key][1:]:
            if s["outcome"] == "accepted":
                assert lab.accepts(s["dev"], dev, s["holdout"], hold)
                assert s["dev"] > dev and s["holdout"] >= hold
                dev, hold = s["dev"], s["holdout"]
            elif s["outcome"] == "rejected":
                assert not lab.accepts(s["dev"], dev, s["holdout"], hold)
            assert s["score"] == dev


def test_scores_bounded(run_dir: Path) -> None:
    result: dict = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    assert all(0.0 <= x <= 1.0 for x in scores(result))


def test_report_well_formed(run_dir: Path, page_check: Callable) -> None:
    page: str = (run_dir / "report.html").read_text(encoding="utf-8")
    parsed = page_check(page)
    text: str = "".join(parsed.text)
    assert "FuturePath Lab" in text
    for cmd in lab.COMMANDS.values():
        assert cmd in text


def test_hostile_ids_render_inert(run_dir: Path, tmp_path: Path, page_check: Callable) -> None:
    result: dict = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    case = result["cases"][0]
    case.update(id=PAYLOAD, split=PAYLOAD, kind=PAYLOAD, source=PAYLOAD, trap=PAYLOAD)
    per_case: dict = result["validation"]["test"]["per_case"]
    per_case[PAYLOAD] = {"coverage": 0.5, "missed": [PAYLOAD]}
    result["pillars"][0].update(id=PAYLOAD, name=PAYLOAD, revision=PAYLOAD)
    probe = result["framework"][0]
    probe.update(id=PAYLOAD, pillar=PAYLOAD, type=PAYLOAD, link=PAYLOAD, text=PAYLOAD, basis=PAYLOAD,
                 falsifier=PAYLOAD, detects=[PAYLOAD])
    rejected: str = result["rejected"][0]
    next(p for p in result["pool"] if p["id"] == rejected)["id"] = PAYLOAD
    result["rejected"][0] = PAYLOAD
    result["undetectable"] = [PAYLOAD]
    result["log_final"][1]["probe"] = PAYLOAD
    (tmp_path / "result.json").write_text(json.dumps(result), encoding="utf-8")
    cli("futurepath_lib.render_html", str(tmp_path))
    page: str = (tmp_path / "report.html").read_text(encoding="utf-8")
    parsed = page_check(page)
    assert "script" not in parsed.tags and "img" not in parsed.tags
    assert PAYLOAD in "".join(parsed.text)
