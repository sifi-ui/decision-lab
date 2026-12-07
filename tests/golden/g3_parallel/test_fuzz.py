"""G3 fuzz: every boundary where outside text enters the parallel-agents path.

- parallel agent YAML (dlab.parallel_config.validate / render_yaml);
- agent and skill names, checked by Python and by the TypeScript tool with the same alphabet;
- prompt and suffix text, which must reach opencode as one unchanged argv element.
"""
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dlab import names, parallel_config

from . import harness

FIELDS: dict[str, dict[str, Any]] = parallel_config.FIELDS
TRAVERSAL: list[str] = ["..", "../x", "../../etc/passwd", "/etc/passwd", "a/b", "a\\b", ".hidden", "-rf", "a b",
                        "a;rm -rf /", "$(id)", "`id`", "a\nb", "a\x00b", "", "x" * 65, "é", "a.b", "~root"]
INJECTIONS: list[str] = ["\nsummarizer_model: evil/x", "\n- item", "'\n\"", "key: value", "{summary_paths}: x",
                         "!!python/object/apply:os.system ['id']", "&anchor *anchor", "--- \n...", "# comment",
                         "\x85  ", "$& $1 `id` $(id)", "\t\r\n"]
HOSTILE_PROMPTS: list[str] = ["$&", "$1", "$'", "$`", "$$", "`whoami`", "$(touch /tmp/pwned)", "{summary_paths}",
                              "'; rm -rf / #", "\\n\\0", "‮﻿", "--model evil/x"]

ident = st.from_regex(names.IDENT, fullmatch=True)
model = st.from_regex(names.MODEL_ID, fullmatch=True)
any_text = st.text(max_size=60)
hostile_text = st.one_of(any_text, st.sampled_from(INJECTIONS),
                         st.builds(lambda a, b: a + b, any_text, st.sampled_from(INJECTIONS)))
clean_text = hostile_text.filter(lambda s: "\x00" not in s)
bmp_text = st.text(alphabet=st.characters(max_codepoint=0xFFFF, exclude_categories=("Cs",)), max_size=20)


def config_strategy() -> st.SearchStrategy[dict[str, Any]]:
    """Valid configs: required keys always, optional keys sometimes, string fields full of hostile text."""
    def number(spec: dict[str, Any]) -> st.SearchStrategy[Any]:
        return st.one_of(st.integers(math.ceil(spec["min"]), int(spec["max"])),
                         st.floats(spec["min"], spec["max"], allow_nan=False))

    optional: dict[str, st.SearchStrategy[Any]] = {
        "instance_models": st.lists(model, max_size=4),
        "timeout_minutes": number(FIELDS["timeout_minutes"]),
        "failure_behavior": st.sampled_from(FIELDS["failure_behavior"]["values"]),
        "max_retries": st.integers(FIELDS["max_retries"]["min"], FIELDS["max_retries"]["max"]),
        "max_instances": st.integers(FIELDS["max_instances"]["min"], FIELDS["max_instances"]["max"]),
        "consolidate_min_succeeded": st.integers(1, 32),
        "subagent_suffix_prompt": clean_text,
        "summarizer_prompt": st.one_of(st.just(""), st.builds(lambda a, b: a + "{summary_paths}" + b,
                                                               clean_text, clean_text)),
        "summarizer_model": model,
    }
    return st.fixed_dictionaries({"name": ident, "description": clean_text, "default_model": model},
                                 optional={k: v for k, v in optional.items()})


@pytest.mark.golden("G3")
@settings(max_examples=150, derandomize=True, deadline=None)
@given(config_strategy())
def test_valid_config_round_trips(raw: dict[str, Any]) -> None:
    cfg: dict[str, Any] = parallel_config.validate(raw)
    text: str = parallel_config.render_yaml(cfg)
    parsed: Any = yaml.safe_load(text)
    assert set(parsed) == {k for k in cfg}
    assert parallel_config.validate(parsed) == cfg
    for key, value in raw.items():
        assert parsed[key] == value


@pytest.mark.golden("G3")
@settings(max_examples=60, derandomize=True, deadline=None)
@given(st.sampled_from(["description", "subagent_suffix_prompt"]), clean_text, st.sampled_from(INJECTIONS))
def test_injection_in_text_cannot_add_keys(field: str, text: str, injection: str) -> None:
    raw: dict[str, Any] = {"name": "worker", "description": "d", "default_model": "fake/m", field: text + injection}
    parsed: Any = yaml.safe_load(parallel_config.render_yaml(raw))
    assert set(parsed) == set(parallel_config.validate(raw))
    assert parsed[field] == text + injection
    assert parsed.get("summarizer_model") is None


bad_values: dict[str, list[Any]] = {
    "name": TRAVERSAL + [None, 3, ["a"]],
    "default_model": ["evil", "../x/y", "a/b c", "A/b", 7],
    "timeout_minutes": [0, -1, 0.01, 1441, float("nan"), float("inf"), True, "60", None],
    "max_retries": [-1, 6, 1.5, True, "2"],
    "max_instances": [0, 33, 2.0, False],
    "consolidate_min_succeeded": [0, 33],
    "failure_behavior": ["ignore", "", "CONTINUE", 1],
    "description": ["x" * 501, "a\x00b", 5, ["x"]],
    "summarizer_prompt": ["no placeholder", "{summary_paths}\x00"],
    "instance_models": ["fake/m", ["fake/m", "../evil"], ["fake/m"] * 33],
}


@pytest.mark.golden("G3")
@settings(max_examples=120, derandomize=True, deadline=None)
@given(st.sampled_from([(k, v) for k, vs in bad_values.items() for v in vs]))
def test_invalid_config_rejected_with_fix(bad: tuple[str, Any]) -> None:
    key, value = bad
    raw: dict[str, Any] = {"name": "worker", "description": "d", "default_model": "fake/m", key: value}
    if value is None and not FIELDS[key]["required"]:
        assert parallel_config.validate(raw)[key] == FIELDS[key].get("default")
        return
    with pytest.raises(ValueError, match="Fix:"):
        parallel_config.validate(raw)


@pytest.mark.golden("G3")
@settings(max_examples=40, derandomize=True, deadline=None)
@given(st.dictionaries(st.text(min_size=1, max_size=20).filter(lambda k: k not in FIELDS), any_text,
                       min_size=1, max_size=3))
def test_unknown_keys_rejected_with_fix(extra: dict[str, Any]) -> None:
    raw: dict[str, Any] = {"name": "worker", "description": "d", "default_model": "fake/m", **extra}
    with pytest.raises(ValueError, match="Fix:"):
        parallel_config.validate(raw)


@pytest.mark.golden("G3")
@settings(max_examples=100, derandomize=True, deadline=None)
@given(st.one_of(st.sampled_from(TRAVERSAL), st.text(max_size=70)))
def test_hostile_agent_names_rejected_by_python(name: str) -> None:
    if names.IDENT.fullmatch(name):
        assert names.agent_name(name) == name
        return
    with pytest.raises(ValueError, match="Fix:"):
        names.agent_name(name)


@pytest.mark.golden("G3")
@settings(max_examples=100, derandomize=True, deadline=None)
@given(ident)
def test_valid_agent_names_pass_python(name: str) -> None:
    assert names.agent_name(name) == name
    assert parallel_config.validate({"name": name, "description": "", "default_model": "fake/m"})["name"] == name


name_batches = st.lists(st.one_of(st.sampled_from(TRAVERSAL), ident, bmp_text), min_size=15, max_size=15)


def python_accepts(name: str) -> bool:
    """Whether dlab.names accepts ``name`` as an agent name."""
    try:
        names.agent_name(name)
    except ValueError:
        return False
    return True


@pytest.fixture(scope="module")
def deps() -> Path:
    """The pinned npm dependencies of the tool."""
    return harness.tool_deps()


@pytest.mark.golden("G3")
@pytest.mark.requires("bun")
@settings(max_examples=4, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(name_batches)
def test_tool_agent_names_match_python(tmp_path_factory: pytest.TempPathFactory, deps: Path,
                                       batch: list[str]) -> None:
    work: Path = tmp_path_factory.mktemp("names") / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(), deps)
    results = harness.call_tool(work, tool, [{"agent": n, "prompts": []} for n in batch])
    for name, r in zip(batch, results, strict=True):
        assert not r["ok"] and "Fix:" in r["error"]
        assert ("Invalid agent name" not in r["error"]) is python_accepts(name), (name, r["error"])
    assert not (work / "parallel").exists()


@pytest.mark.golden("G3")
@pytest.mark.requires("bun")
@settings(max_examples=4, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(name_batches)
def test_tool_skill_names_match_python(tmp_path_factory: pytest.TempPathFactory, deps: Path,
                                       batch: list[str]) -> None:
    work: Path = tmp_path_factory.mktemp("skills") / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(), deps)
    calls: list[dict[str, Any]] = []
    for n, skill in enumerate(batch):
        agent: str = f"s{n}"
        (work / ".opencode" / "agents" / f"{agent}.md").write_text(
            f"---\nmode: subagent\nskills: [{json.dumps(skill)}]\n---\nbody\n")
        (work / ".opencode" / "parallel_agents" / f"{agent}.yaml").write_text(
            parallel_config.render_yaml({"name": agent, "description": "d", "default_model": "fake/m"}))
        calls.append({"agent": agent, "prompts": []})
    results = harness.call_tool(work, tool, calls)
    for skill, r in zip(batch, results, strict=True):
        assert not r["ok"] and "Fix:" in r["error"]
        assert ("Invalid skill name" not in r["error"]) is python_accepts(skill), (skill, r["error"])
    assert not (work / "parallel").exists()


prompt_text = st.one_of(st.sampled_from(HOSTILE_PROMPTS), st.text(max_size=80),
                        st.builds(lambda a, b, c: a + b + c, st.text(max_size=20), st.sampled_from(HOSTILE_PROMPTS),
                                  st.text(max_size=20)))
safe_prompt = prompt_text.filter(lambda s: "\x00" not in s and not re.search(r"^FAKE_SCENARIO=", s, re.M))


@pytest.mark.golden("G3")
@pytest.mark.requires("bun", "git")
@settings(max_examples=3, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(st.lists(safe_prompt, min_size=1, max_size=4), safe_prompt)
def test_prompts_reach_opencode_unchanged(tmp_path_factory: pytest.TempPathFactory, fake_opencode: Path,
                                          deps: Path, prompts: list[str], suffix: str) -> None:
    work: Path = tmp_path_factory.mktemp("prompts") / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(subagent_suffix_prompt=suffix), deps)
    before: int = len(harness.recorded_calls(fake_opencode))
    (result,) = harness.call_tool(work, tool, [{"agent": harness.AGENT, "prompts": prompts}])
    assert result["ok"], result
    calls = [c for c in harness.recorded_calls(fake_opencode)[before:] if Path(c["cwd"]).parent.parent.parent == work]
    assert len(calls) == len(prompts)
    for c in calls:
        n: int = int(Path(c["cwd"]).name.removeprefix("instance-"))
        assert c["argv"][-1] == c["prompt"]
        assert c["prompt"].endswith("\n\n" + prompts[n - 1] + "\n\n" + suffix)
    (state,) = harness.run_states(work)
    assert all(i["status"] == "succeeded" for i in state["instances"])


@pytest.mark.golden("G3")
@pytest.mark.requires("bun")
def test_nul_in_prompt_rejected_by_tool(tmp_path: Path, deps: Path) -> None:
    work: Path = tmp_path / "work"
    work.mkdir()
    tool: Path = harness.seed(work, harness.base_config(), deps)
    (r,) = harness.call_tool(work, tool, [{"agent": harness.AGENT, "prompts": ["ok", "a\x00b"]}])
    assert not r["ok"] and "NUL" in r["error"] and "Fix:" in r["error"]
    assert not (work / "parallel").exists()
