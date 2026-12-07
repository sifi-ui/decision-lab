"""G1 conformance: the session state machine in code equals the one TLC explores in Session.tla."""
import pytest

from dlab import session
from tests.golden.g1_run.session_kit import spec_transitions


@pytest.mark.golden("G1")
def test_transitions_match_spec() -> None:
    """golden.tlc.transitions(Session.tla, Session.cfg, "status") == session.TRANSITIONS."""
    assert spec_transitions() == session.TRANSITIONS


@pytest.mark.golden("G1")
def test_statuses_match_spec() -> None:
    """Every status in the code's enum occurs in the spec's reachable graph and vice versa."""
    in_spec: set[str] = {s for pair in spec_transitions() for s in pair}
    assert in_spec == {s.value for s in session.Status}
