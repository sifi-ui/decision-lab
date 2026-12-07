"""G5 conformance: the install transitions TLC explores equal dlab.install.TRANSITIONS."""
from pathlib import Path

import pytest

from dlab import install
from golden import tlc

SPEC: Path = Path(__file__).resolve().parents[3] / "golden" / "specs" / "install"
TLA: Path = SPEC / "Install.tla"


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_transitions_match_spec() -> None:
    """Every `step` edge in TLC's reachable graph is in the code table, and nothing more."""
    assert tlc.transitions(TLA, SPEC / "Install.cfg", "step") == set(install.TRANSITIONS)


@pytest.mark.golden("G5")
def test_every_seen_slot_has_one_outcome() -> None:
    """The code decides by the table: each slot classification has exactly one successor."""
    assert {s: install.next_step(s) for s in ("absent", "owned", "foreign")} == {
        "absent": "installed", "owned": "installed", "foreign": "refused"}


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_non_atomic_write_breaks_whole_file_or_nothing() -> None:
    """Writing in place instead of temp file + rename lets a crash leave a partial command."""
    res: tlc.TLCResult = tlc.run(TLA, SPEC / "Install_nonatomic_broken.cfg")
    assert "WholeFileOrNothing" in res.violated


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_unchecked_overwrite_breaks_never_clobber() -> None:
    """Dropping the ownership check (the old unconditional write) clobbers a foreign command."""
    res: tlc.TLCResult = tlc.run(TLA, SPEC / "Install_broken.cfg")
    assert "NeverClobberForeignCommand" in res.violated
