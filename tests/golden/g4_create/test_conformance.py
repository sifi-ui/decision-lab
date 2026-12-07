"""G4 conformance: the create-protocol phase changes TLC explores equal dlab.create_dpack.TRANSITIONS."""
from pathlib import Path

import pytest

from dlab import create_dpack
from golden import tlc

SPEC: Path = Path(__file__).resolve().parents[3] / "golden" / "specs" / "create"
TLA: Path = SPEC / "CreateDpack.tla"


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_transitions_match_spec() -> None:
    """Every `phase` edge in TLC's reachable graph is in the code table, and nothing more."""
    assert tlc.transitions(TLA, SPEC / "CreateDpack.cfg", "phase") == set(create_dpack.TRANSITIONS)


@pytest.mark.golden("G4")
@pytest.mark.requires("java")
def test_unsafe_overwrite_breaks_the_property() -> None:
    """Delete-then-write without an ownership check leaves partial or foreign-deleting states."""
    res: tlc.TLCResult = tlc.run(TLA, SPEC / "CreateDpack_broken.cfg")
    assert "NeverPartialOrForeignDelete" in res.violated


@pytest.mark.golden("G4")
def test_code_refuses_moves_outside_the_table() -> None:
    """The table is enforced at run time: illegal phase changes raise with a Fix:."""
    history: list[str] = []
    create_dpack.advance(history, "idle")
    with pytest.raises(ValueError, match="Fix:"):
        create_dpack.advance(history, "swapped")
    with pytest.raises(ValueError, match="Fix:"):
        create_dpack.advance([], "building")
    assert history == ["idle"]
    assert {p for pair in create_dpack.TRANSITIONS for p in pair} == set(create_dpack.PHASES)


@pytest.mark.golden("G4")
def test_target_policy_matches_spec_allowed() -> None:
    """check_target permits exactly the spec's Allowed: absent, empty, or owned with overwrite."""
    for kind in create_dpack.TARGET_KINDS:
        for overwrite in (False, True):
            spec_allowed: bool = kind in ("absent", "empty") or (kind == "owned" and overwrite)
            assert create_dpack.target_allowed(kind, overwrite) is spec_allowed
