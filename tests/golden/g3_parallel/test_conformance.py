"""G3 conformance: the per-instance transitions TLC reaches equal the code's transition table."""
import json
import re
from pathlib import Path

import pytest

from dlab import parallel_config
from dlab.parallel_tool import PARALLEL_AGENTS_SOURCE
from golden import registry, tlc

SPEC: dict[str, str] = registry.load()["specs"]["parallel"]
TLA: Path = registry.ROOT / SPEC["module"]
CFG: Path = registry.ROOT / SPEC["config"]
STATUS_VAR: str = "status"


@pytest.fixture(scope="module")
def graph() -> tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]:
    """TLC's full reachable state graph of the correct model."""
    return tlc.state_graph(TLA, CFG)


def instance_statuses(value: str) -> list[str]:
    """Split TLC's ``<<pending, running, ...>>`` (statuses are model values) into one status per instance."""
    return re.findall(r"\w+", value)


def per_instance_transitions(graph: tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]) -> set[tuple[str, str]]:
    """Project the ``status`` function onto single instances: every (before, after) one instance takes."""
    states, edges = graph
    found: set[tuple[str, str]] = set()
    for src, dst, _ in edges:
        before = instance_statuses(states[src][STATUS_VAR])
        after = instance_statuses(states[dst][STATUS_VAR])
        found |= {(a, b) for a, b in zip(before, after, strict=True) if a != b}
    return found


@pytest.mark.golden("G3")
@pytest.mark.requires("java")
def test_spec_transitions_equal_code_table(graph: tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]) -> None:
    assert per_instance_transitions(graph) == parallel_config.TRANSITIONS


@pytest.mark.golden("G3")
@pytest.mark.requires("java")
def test_spec_states_equal_code_states(graph: tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]) -> None:
    states, _ = graph
    reached: set[str] = {s for v in states.values() for s in instance_statuses(v[STATUS_VAR])}
    code_states: set[str] = {s for pair in parallel_config.TRANSITIONS for s in pair}
    assert reached == code_states
    assert parallel_config.INITIAL_STATE == "pending"
    terminal: set[str] = {a for a in code_states if not any(x == a for x, _ in parallel_config.TRANSITIONS)}
    assert terminal == parallel_config.TERMINAL_STATES


@pytest.mark.golden("G3")
@pytest.mark.requires("java")
def test_consolidator_reached_in_spec(graph: tuple[dict[str, dict[str, str]], list[tuple[str, str, str]]]) -> None:
    states, _ = graph
    assert {v["consolidated"] for v in states.values()} == {"TRUE", "FALSE"}
    assert {v["policy"] for v in states.values()} == set(parallel_config.FIELDS["failure_behavior"]["values"])


@pytest.mark.golden("G3")
def test_tool_embeds_the_same_table() -> None:
    start: int = PARALLEL_AGENTS_SOURCE.index("const EMBEDDED: Embedded = ") + len("const EMBEDDED: Embedded = ")
    embedded, _ = json.JSONDecoder().raw_decode(PARALLEL_AGENTS_SOURCE[start:])
    assert embedded["schema"] == parallel_config.SCHEMA
    table = {tuple(t) for t in embedded["schema"]["instance_states"]["transitions"]}
    assert table == parallel_config.TRANSITIONS


@pytest.mark.golden("G3")
@pytest.mark.parametrize("before,after", [("succeeded", "running"), ("failed", "retrying"), ("pending", "succeeded"),
                                          ("retrying", "failed"), ("timed_out", "running"), ("running", "pending")])
def test_illegal_transitions_refused(before: str, after: str) -> None:
    with pytest.raises(ValueError, match="Fix:"):
        parallel_config.check_transition(before, after)


@pytest.mark.golden("G3")
def test_legal_transitions_accepted() -> None:
    for before, after in parallel_config.TRANSITIONS:
        parallel_config.check_transition(before, after)
