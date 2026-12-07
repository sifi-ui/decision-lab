"""G2 fuzz: hostile --continue-dir paths and .state.json contents at the resume boundary."""
import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dlab import names
from dlab.cli import create_parser
from dlab.config import load_dpack_config
from dlab.run import cmd_run
from dlab.session import Status, advance, create_session, validate_resume
from tests.golden.g1_run.session_kit import seed_data, seed_dpack, statuses

HOSTILE_PATHS: list[str] = [
    "/", "/etc", "..", "../..", ".", "~", "$(id)", "`id`", "x; rm -rf ~", "a\x00b", "/dev/null",
    "nonexistent/../../etc", "dlab", "tests", "-rf", "--prompt", "\n", "A" * 300,
]
TEXT: st.SearchStrategy[str] = st.text(st.characters(exclude_categories=("Cs",)), max_size=60)
FUZZ: settings = settings(max_examples=25, deadline=None, derandomize=True,
                          suppress_health_check=[HealthCheck.function_scoped_fixture])
RUN_FUZZ: settings = settings(max_examples=10, deadline=None, derandomize=True,
                              suppress_health_check=[HealthCheck.function_scoped_fixture])


def _failed_session(root: Path, work_name: str) -> tuple[Path, Path]:
    """Create a seeded pack and a session in it that has run and failed."""
    pack: Path = seed_dpack(root)
    config: dict[str, Any] = load_dpack_config(str(pack))
    work: Path = root / work_name
    create_session(config, [str(seed_data(root))], work_dir=str(work), orchestrator_model=config["default_model"])
    (work / "_opencode_logs" / "main.log").write_text("first run\n")
    advance(work, Status.RUNNING.value)
    advance(work, Status.FAILED.value)
    return pack, work


def _snapshot(work: Path) -> dict[str, bytes]:
    """Every file under ``work`` with its bytes."""
    return {str(p): p.read_bytes() for p in work.rglob("*") if p.is_file()}


@pytest.mark.golden("G2")
@RUN_FUZZ
@given(path=st.one_of(st.sampled_from(HOSTILE_PATHS), TEXT))
def test_hostile_continue_dir_refused(path: str, tmp_path: Path, fake_opencode: Path,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    """Any --continue-dir that is not this pack's resumable session is refused with a Fix, touching nothing."""
    root: Path = tmp_path / uuid.uuid4().hex
    pack, work = _failed_session(root, "session")
    before: dict[str, bytes] = _snapshot(work)
    calls_before: str = fake_opencode.read_text() if fake_opencode.exists() else ""
    args = create_parser().parse_args(["--dpack", str(pack), f"--continue-dir={path}", "--prompt=x",
                                       "--no-sandboxing"])

    assert cmd_run(args) == 1
    assert "Fix:" in capsys.readouterr().err
    assert _snapshot(work) == before
    assert (fake_opencode.read_text() if fake_opencode.exists() else "") == calls_before


@pytest.mark.golden("G2")
@RUN_FUZZ
@given(work_name=st.from_regex(names.IDENT, fullmatch=True))
def test_valid_continue_dir_resumes(work_name: str, tmp_path: Path, fake_opencode: Path) -> None:
    """A failed session in any validly named directory resumes (into a copy) to completed."""
    root: Path = tmp_path / uuid.uuid4().hex
    pack, work = _failed_session(root, work_name)
    before: dict[str, bytes] = _snapshot(work)
    copy: Path = root / f"copy-{uuid.uuid4().hex[:8]}"
    args = create_parser().parse_args(["--dpack", str(pack), f"--continue-dir={work}", "--prompt=again",
                                       "--work-dir", str(copy), "--no-sandboxing"])

    assert cmd_run(args) == 0
    assert _snapshot(work) == before
    assert statuses(copy) == ["created", "running", "failed", "running", "completed"]
    assert (copy / "_opencode_logs" / "main.log").read_text().startswith("first run\n")


@pytest.mark.golden("G2")
@FUZZ
@given(content=st.one_of(
    TEXT,
    st.sampled_from(["", "null", "[]", "{}", '{"status": "completed"}', '{"status": "running", "pid": "x"}',
                     '{"status": 1}', '{"status": "created", "history": "bad"}', "{" * 50]),
    st.dictionaries(st.sampled_from(["status", "dpack_name", "history", "pid"]),
                    st.one_of(st.none(), st.integers(), TEXT, st.sampled_from([s.value for s in Status])),
                    max_size=4).map(json.dumps),
))
def test_state_file_rejected_or_resumable(content: str) -> None:
    """Hostile .state.json is refused with a Fix, or it names a resumable status of this pack."""
    with tempfile.TemporaryDirectory() as tmp:
        work: Path = Path(tmp)
        (work / "_opencode_logs").mkdir()
        (work / ".state.json").write_text(content, encoding="utf-8")
        try:
            state: dict[str, Any] = validate_resume(str(work), "seeded")
        except ValueError as e:
            assert "Fix:" in str(e)
            assert (work / ".state.json").read_text(encoding="utf-8") == content
            return
    assert state["dpack_name"] == "seeded"
    assert state["status"] in {s.value for s in Status} - {Status.COMPLETED.value}


@pytest.mark.golden("G2")
@FUZZ
@given(status=st.sampled_from([s.value for s in Status if s != Status.COMPLETED]))
def test_valid_state_file_passes(status: str) -> None:
    """A well-formed state in any non-final status of this pack validates."""
    with tempfile.TemporaryDirectory() as tmp:
        work: Path = Path(tmp)
        (work / "_opencode_logs").mkdir()
        (work / ".state.json").write_text(json.dumps({"status": status, "dpack_name": "seeded", "pid": None}))
        assert validate_resume(str(work), "seeded")["status"] == status
