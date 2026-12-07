"""G3 end to end: the real parallel-agents tool, run by bun, against the fake opencode.

Each run seeds a session work dir, calls the tool the way opencode does, and checks what the
tool actually wrote: every instance settled, the recorded status history only takes moves TLC
allows, the consolidator ran only when the gate allowed, prompts reached opencode literally,
and no process outlived the run.
"""
import json
import re
import subprocess
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from dlab import parallel_config
from golden import registry, tlc

from . import harness

SPEC: dict[str, str] = registry.load()["specs"]["parallel"]
HOSTILE: str = "use $& and $' and $1 and `whoami` and $(id) and {summary_paths} literally"
SUFFIX: str = "Write summary.md. Keep $& $$ `x` as is."
SUMMARIZER: str = "Compare $& / $1 / `ls`:\n{summary_paths}\nDone {summary_paths}"
FAST_TIMEOUT: float = parallel_config.FIELDS["timeout_minutes"]["min"]


@pytest.fixture(scope="module")
def deps() -> Path:
    """The pinned npm dependencies of the tool."""
    return harness.tool_deps()


@pytest.fixture(scope="module")
def spec_transitions() -> set[tuple[str, str]]:
    """Per-instance transitions of the TLC model."""
    states, edges = tlc.state_graph(registry.ROOT / SPEC["module"], registry.ROOT / SPEC["config"])
    found: set[tuple[str, str]] = set()
    for src, dst, _ in edges:
        a, b = re.findall(r"\w+", states[src]["status"]), re.findall(r"\w+", states[dst]["status"])
        found |= {(x, y) for x, y in zip(a, b, strict=True) if x != y}
    return found


def scenario(name: str, tag: str = "") -> str:
    """A prompt that selects the fake's behaviour for this instance and carries hostile text."""
    return f"task {tag} {HOSTILE}\nFAKE_SCENARIO={name}"


def run(tmp_path: Path, deps: Path, prompts: list[str], **cfg: Any) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Seed a work dir, call the tool once, return (tool result, state file, work dir)."""
    work: Path = tmp_path / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(**cfg), deps)
    (result,) = harness.call_tool(work, tool, [{"agent": harness.AGENT, "prompts": prompts}])
    (state,) = harness.run_states(work)
    return result, state, work


def assert_settled_and_legal(state: dict[str, Any], spec_transitions: set[tuple[str, str]]) -> None:
    assert {tuple(t) for t in state["transitions"]} == spec_transitions
    assert state["finished_at"]
    for inst in state["instances"]:
        history: list[str] = [h["status"] for h in inst["history"]]
        assert history[0] == "pending"
        assert inst["status"] == history[-1] in parallel_config.TERMINAL_STATES
        pairs = set(pairwise(history))
        assert pairs <= spec_transitions, f"{inst['id']} took a move TLC does not allow: {pairs - spec_transitions}"


def assert_gate(state: dict[str, Any], calls: list[dict[str, Any]]) -> None:
    succeeded: int = sum(i["status"] == "succeeded" for i in state["instances"])
    allowed: bool = succeeded >= state["config"]["consolidate_min_succeeded"] and not state["cancelled"]
    consolidator_calls = [c for c in calls if Path(c["cwd"]).name.startswith("run-")]
    assert state["consolidator"]["ran"] is allowed
    assert len(consolidator_calls) == int(allowed)


def assert_prompts_literal(work: Path, prompts: list[str], calls: list[dict[str, Any]]) -> None:
    instance_calls = [c for c in calls if Path(c["cwd"]).name.startswith("instance-")]
    assert instance_calls
    for c in instance_calls:
        n: int = int(Path(c["cwd"]).name.removeprefix("instance-"))
        assert c["argv"][-1] == c["prompt"]
        assert c["prompt"].endswith("\n\n" + prompts[n - 1] + "\n\n" + SUFFIX)


def assert_logs_are_ndjson(work: Path) -> None:
    """Every line of every opencode log is one JSON event; stderr went to its own file."""
    logs: list[Path] = sorted((work / "_opencode_logs").glob("*/*.log"))
    assert logs
    for log in logs:
        for n, line in enumerate(log.read_text().splitlines(), 1):
            assert isinstance(json.loads(line), dict), f"{log.name}:{n} is not a JSON event: {line!r}"
        stderr: Path = log.with_suffix(".stderr")
        assert stderr.is_file() and "DEBUG fake opencode" in stderr.read_text()


def assert_no_leftover_processes(tmp_path: Path) -> None:
    found = subprocess.run(["pgrep", "-f", str(tmp_path)], capture_output=True, text=True)
    assert found.stdout.strip() == "", f"processes outlived the run: {found.stdout}"


@pytest.mark.golden("G3")
@pytest.mark.requires("bun", "java", "git")
def test_retry_policy_mixed_scenarios(tmp_path: Path, fake_opencode: Path, deps: Path,
                                      spec_transitions: set[tuple[str, str]]) -> None:
    prompts: list[str] = [scenario("ok", "1"), scenario("fail", "2"), scenario("hang", "3"),
                          scenario(f"flaky:{tmp_path / 'flaky-marker'}", "4")]
    result, state, work = run(tmp_path, deps, prompts, timeout_minutes=FAST_TIMEOUT, failure_behavior="retry",
                              max_retries=1, consolidate_min_succeeded=2, subagent_suffix_prompt=SUFFIX,
                              summarizer_prompt=SUMMARIZER)
    assert result["ok"], result
    calls = harness.recorded_calls(fake_opencode)
    assert_settled_and_legal(state, spec_transitions)
    assert [i["status"] for i in state["instances"]] == ["succeeded", "failed", "timed_out", "succeeded"]
    assert [i["attempts"] for i in state["instances"]] == [1, 2, 2, 2]
    assert [h["status"] for h in state["instances"][3]["history"]] == [
        "pending", "running", "retrying", "running", "succeeded"]
    assert_gate(state, calls)
    assert state["consolidator"]["ran"] is True
    assert_prompts_literal(work, prompts, calls)
    (cons,) = [c for c in calls if Path(c["cwd"]).name.startswith("run-")]
    summaries = [str(Path(state["run_dir"]) / f"instance-{n}" / "summary.md") for n in (1, 4)]
    listing: str = "\n".join(f"- {p}" for p in summaries)
    assert cons["prompt"].endswith("Compare $& / $1 / `ls`:\n" + listing + "\nDone " + listing)
    assert "## Consolidated Summary" in result["output"]
    assert_logs_are_ndjson(work)
    assert_no_leftover_processes(tmp_path)

    inst_dir: Path = Path(state["run_dir"]) / "instance-1"
    agent_md: str = (inst_dir / ".opencode" / "agents" / f"{harness.AGENT}.md").read_text()
    assert agent_md == harness.AGENT_MD.replace("mode: subagent\nskills", "mode: primary\nskills")
    assert (inst_dir / ".opencode" / "skills" / "alpha" / "SKILL.md").is_file()
    assert (inst_dir / "data" / "input.csv").is_file()
    assert not (inst_dir / ".opencode" / "tools" / "parallel-agents.ts").exists()


@pytest.mark.golden("G3")
@pytest.mark.requires("bun", "java", "git")
def test_continue_policy_below_quorum_skips_consolidator(tmp_path: Path, fake_opencode: Path, deps: Path,
                                                         spec_transitions: set[tuple[str, str]]) -> None:
    prompts: list[str] = [scenario("ok"), scenario("fail"), scenario("hang")]
    result, state, work = run(tmp_path, deps, prompts, timeout_minutes=FAST_TIMEOUT, failure_behavior="continue",
                              consolidate_min_succeeded=2, subagent_suffix_prompt=SUFFIX,
                              summarizer_prompt=SUMMARIZER)
    assert result["ok"], result
    calls = harness.recorded_calls(fake_opencode)
    assert_settled_and_legal(state, spec_transitions)
    assert [i["status"] for i in state["instances"]] == ["succeeded", "failed", "timed_out"]
    assert [i["attempts"] for i in state["instances"]] == [1, 1, 1]
    assert_gate(state, calls)
    assert state["consolidator"]["ran"] is False
    assert "Consolidator not run (1 succeeded, 2 required)" in result["output"]
    assert_logs_are_ndjson(work)
    assert_prompts_literal(work, prompts, calls)
    assert_no_leftover_processes(tmp_path)


@pytest.mark.golden("G3")
@pytest.mark.requires("bun", "java", "git")
def test_fail_fast_stops_the_others(tmp_path: Path, fake_opencode: Path, deps: Path,
                                    spec_transitions: set[tuple[str, str]]) -> None:
    prompts: list[str] = [scenario("slow:30"), scenario("fail"), scenario("hang"), scenario("ok")]
    result, state, work = run(tmp_path, deps, prompts, timeout_minutes=5, failure_behavior="fail_fast",
                              consolidate_min_succeeded=1, subagent_suffix_prompt=SUFFIX,
                              summarizer_prompt=SUMMARIZER)
    assert result["ok"], result
    calls = harness.recorded_calls(fake_opencode)
    assert_settled_and_legal(state, spec_transitions)
    statuses: list[str] = [i["status"] for i in state["instances"]]
    assert statuses[0] == statuses[1] == statuses[2] == "failed"
    assert statuses[3] in ("succeeded", "failed")
    assert state["cancelled"] == "instance-2 failed"
    for n in (0, 2):
        assert state["instances"][n]["history"][-1]["reason"] == "cancelled: instance-2 failed"
    assert_gate(state, calls)
    assert state["consolidator"]["ran"] is False
    assert_no_leftover_processes(tmp_path)


@pytest.mark.golden("G3")
@pytest.mark.requires("bun")
def test_hostile_names_and_inputs_rejected_before_any_run(tmp_path: Path, fake_opencode: Path, deps: Path) -> None:
    work: Path = tmp_path / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(), deps)
    evil: Path = work / ".opencode" / "agents" / "evil.md"
    evil.write_text("---\nmode: subagent\nskills: ['../../../etc']\n---\nbody\n")
    (work / ".opencode" / "parallel_agents" / "evil.yaml").write_text(
        "name: evil\ndescription: d\ndefault_model: fake/m\n")
    results = harness.call_tool(work, tool, [
        {"agent": "../worker", "prompts": ["x"]},
        {"agent": "/etc/passwd", "prompts": ["x"]},
        {"agent": "evil", "prompts": ["x"]},
        {"agent": harness.AGENT, "prompts": ["a\x00b"]},
        {"agent": harness.AGENT, "prompts": []},
        {"agent": harness.AGENT, "prompts": ["x"] * 6},
        {"agent": harness.AGENT, "prompts": ["x"], "models": ["../evil"]},
    ])
    for r in results:
        assert not r["ok"] and "Fix:" in r["error"], r
    assert "Invalid agent name" in results[0]["error"] and "Invalid agent name" in results[1]["error"]
    assert "Invalid skill name" in results[2]["error"]
    assert "NUL" in results[3]["error"]
    assert not (work / "parallel").exists()
    assert harness.recorded_calls(fake_opencode) == []
