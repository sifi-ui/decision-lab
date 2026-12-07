"""G2 conformance: resume edges in code equal those TLC explores in Session.tla."""
import pytest

from dlab import session
from tests.golden.g1_run.session_kit import spec_transitions


@pytest.mark.golden("G2")
def test_transitions_match_spec() -> None:
    """golden.tlc.transitions(Session.tla, Session.cfg, "status") == session.TRANSITIONS."""
    assert spec_transitions() == session.TRANSITIONS


@pytest.mark.golden("G2")
def test_resume_edges() -> None:
    """Every resumable status can move to running in both; completed is final in both."""
    for status in session.RESUMABLE:
        assert (status, "running") in spec_transitions()
        assert (status, "running") in session.TRANSITIONS
    assert {(a, b) for a, b in spec_transitions() if b == "running"} == {
        (s, "running") for s in session.RESUMABLE}
    assert not [pair for pair in spec_transitions() if pair[0] == "completed"]
    assert not [pair for pair in session.TRANSITIONS if pair[0] == "completed"]
