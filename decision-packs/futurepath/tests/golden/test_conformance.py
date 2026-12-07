"""G7 conformance: the TLA+ model of the hill-climb and lab.py agree.

- The phase transitions TLC reaches equal ``lab.TRANSITIONS``.
- On every (dev, holdout, candidate dev, candidate holdout) score grid point TLC
  decides, ``lab.accepts`` reaches the same accept/reject verdict.
"""
import re
from pathlib import Path

import pytest
from futurepath_lib import lab

from golden import tlc

pytestmark = [pytest.mark.golden("G7"), pytest.mark.requires("java")]


def max_score(cfg: Path) -> int:
    """MaxScore from the correct model config."""
    m = re.search(r"MaxScore\s*=\s*(\d+)", cfg.read_text(encoding="utf-8"))
    assert m is not None
    return int(m.group(1))


def test_transitions_match_tlc(tlc_transitions: set[tuple[str, str]]) -> None:
    assert tlc_transitions == lab.TRANSITIONS


def test_advance_refuses_moves_outside_the_table() -> None:
    phases: list[str] = ["start", "proposed", "scored", "accepted", "rejected", "done"]
    for a in phases:
        for b in phases:
            history: list[str] = ["start"] if a == "start" else ["start", a]
            if (a, b) in lab.TRANSITIONS:
                lab.advance(history, b)
                assert history[-1] == b
            else:
                with pytest.raises(ValueError, match="Fix:"):
                    lab.advance(history, b)


def test_acceptance_rule_matches_spec_on_score_grid(spec: tuple[Path, Path]) -> None:
    tla, cfg = spec
    top: int = max_score(cfg)
    states, edges = tlc.state_graph(tla, cfg)
    verdicts: dict[tuple[int, int, int, int], bool] = {}
    for src, dst, _ in edges:
        a, b = states[src], states[dst]
        if a["phase"] == "scored" and b["phase"] in ("accepted", "rejected"):
            key = (int(a["dev"]), int(a["hold"]), int(a["cdev"]), int(a["chold"]))
            verdicts[key] = b["phase"] == "accepted"
    assert len(verdicts) == (top + 1) ** 4, "TLC should decide every grid point"
    for (dev, hold, cdev, chold), spec_accepts in verdicts.items():
        got: bool = lab.accepts(cdev / top, dev / top, chold / top, hold / top)
        assert got is spec_accepts, (dev, hold, cdev, chold)
