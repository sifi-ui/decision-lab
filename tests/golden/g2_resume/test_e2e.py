"""G2 end to end: fail, interrupt or crash a run, then resume it with --continue-dir."""
import os
import signal
import time
from pathlib import Path

import pytest

from tests.golden.g1_run.session_kit import (
    calls,
    history_pairs,
    read_state,
    run_cli,
    seed_data,
    seed_dpack,
    spec_transitions,
    start_cli,
    statuses,
)


def _first_run(tmp_path: Path, scenario: str) -> tuple[Path, Path]:
    """Run a seeded pack once with ``scenario``; return (pack, work dir)."""
    pack: Path = seed_dpack(tmp_path)
    work: Path = tmp_path / "work"
    run_cli(["--dpack", str(pack), "--data", str(seed_data(tmp_path)), "--prompt", "first",
             "--work-dir", str(work), "--no-sandboxing"], home=tmp_path, scenario=scenario)
    return pack, work


def _resume(pack: Path, work: Path, home: Path, answer: str = "y\n", extra: list[str] | None = None):
    """Resume ``work`` with the real CLI, answering the confirmation prompt."""
    return run_cli(["--dpack", str(pack), "--continue-dir", str(work), "--prompt", "continue please",
                    "--no-sandboxing", *(extra or [])], home=home, stdin=answer)


def _wait_for(path: Path, timeout: float = 30) -> None:
    """Wait until ``path`` exists."""
    deadline: float = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert path.exists(), f"{path} never appeared"


@pytest.mark.golden("G2")
def test_resume_after_failure_appends(tmp_path: Path, fake_opencode: Path) -> None:
    """Resuming a failed session keeps its state and data and appends to main.log."""
    pack, work = _first_run(tmp_path, "fail")
    assert read_state(work)["status"] == "failed"
    log: Path = work / "_opencode_logs" / "main.log"
    before_log: str = log.read_text()
    before_state = read_state(work)

    proc = _resume(pack, work, tmp_path)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    after_log: str = log.read_text()
    assert after_log.startswith(before_log)
    assert len(after_log) > len(before_log)
    after_state = read_state(work)
    assert after_state["status"] == "completed"
    assert after_state["history"][:len(before_state["history"])] == before_state["history"]
    assert after_state["dpack_name"] == before_state["dpack_name"]
    assert after_state["data_dir"] == before_state["data_dir"]
    assert (work / "data" / "sales.csv").is_file()
    assert statuses(work) == ["created", "running", "failed", "running", "completed"]
    assert history_pairs(work) <= spec_transitions()
    recorded = calls(fake_opencode)
    assert [c["cwd"] for c in recorded] == [str(work.resolve())] * 2
    assert recorded[1]["argv"][-1].endswith("continue please")


@pytest.mark.golden("G2")
def test_resume_after_interrupt(tmp_path: Path, fake_opencode: Path) -> None:
    """An interrupted session resumes to completion through legal transitions."""
    pack: Path = seed_dpack(tmp_path)
    work: Path = tmp_path / "work"
    proc = start_cli(["--dpack", str(pack), "--data", str(seed_data(tmp_path)), "--prompt", "first",
                      "--work-dir", str(work), "--no-sandboxing"], home=tmp_path, scenario="hang")
    try:
        _wait_for(fake_opencode)
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert read_state(work)["status"] == "interrupted"

    resumed = _resume(pack, work, tmp_path)

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert statuses(work) == ["created", "running", "interrupted", "running", "completed"]
    assert history_pairs(work) <= spec_transitions()


@pytest.mark.golden("G2")
def test_resume_after_crash_recovers(tmp_path: Path, fake_opencode: Path) -> None:
    """A run killed outright (state left running, pid dead) is recovered as interrupted, then resumed."""
    pack: Path = seed_dpack(tmp_path)
    work: Path = tmp_path / "work"
    proc = start_cli(["--dpack", str(pack), "--data", str(seed_data(tmp_path)), "--prompt", "first",
                      "--work-dir", str(work), "--no-sandboxing"], home=tmp_path, scenario="hang")
    try:
        _wait_for(fake_opencode)
        os.killpg(proc.pid, signal.SIGKILL)
    finally:
        proc.wait(timeout=30)
    assert read_state(work)["status"] == "running"
    log_before: str = (work / "_opencode_logs" / "main.log").read_text()

    resumed = _resume(pack, work, tmp_path)

    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert statuses(work) == ["created", "running", "interrupted", "running", "completed"]
    assert history_pairs(work) <= spec_transitions()
    assert (work / "_opencode_logs" / "main.log").read_text().startswith(log_before)


@pytest.mark.golden("G2")
def test_resume_completed_refused(tmp_path: Path, fake_opencode: Path) -> None:
    """Resuming a completed session is refused with a Fix and changes nothing."""
    pack, work = _first_run(tmp_path, "ok")
    snapshot: dict[str, bytes] = {str(p): p.read_bytes() for p in work.rglob("*") if p.is_file()}

    proc = _resume(pack, work, tmp_path)

    assert proc.returncode == 1
    assert "already completed" in proc.stderr
    assert "Fix:" in proc.stderr
    assert {str(p): p.read_bytes() for p in work.rglob("*") if p.is_file()} == snapshot
    assert len(calls(fake_opencode)) == 1


@pytest.mark.golden("G2")
def test_resume_foreign_dir_refused(tmp_path: Path, fake_opencode: Path) -> None:
    """A directory from another decision-pack, or not a session at all, is refused untouched."""
    _, work = _first_run(tmp_path, "fail")
    other: Path = seed_dpack(tmp_path, name="other")
    state_before: bytes = (work / ".state.json").read_bytes()

    proc = _resume(other, work, tmp_path)
    assert proc.returncode == 1
    assert "belongs to decision-pack 'seeded'" in proc.stderr
    assert "Fix:" in proc.stderr
    assert (work / ".state.json").read_bytes() == state_before

    plain: Path = tmp_path / "plain"
    (plain / ".opencode").mkdir(parents=True)
    (plain / ".opencode" / "keep.md").write_text("mine")
    proc = _resume(other, plain, tmp_path)
    assert proc.returncode == 1
    assert "Fix:" in proc.stderr
    assert (plain / ".opencode" / "keep.md").read_text() == "mine"
    assert sorted(p.name for p in plain.iterdir()) == [".opencode"]


@pytest.mark.golden("G2")
def test_resume_declined_changes_nothing(tmp_path: Path, fake_opencode: Path) -> None:
    """Answering no at the confirmation leaves the session as it was."""
    pack, work = _first_run(tmp_path, "fail")
    state_before: bytes = (work / ".state.json").read_bytes()

    proc = _resume(pack, work, tmp_path, answer="n\n")

    assert proc.returncode == 0
    assert "Aborted." in proc.stdout
    assert (work / ".state.json").read_bytes() == state_before
    assert len(calls(fake_opencode)) == 1


@pytest.mark.golden("G2")
def test_resume_into_copy_keeps_original(tmp_path: Path, fake_opencode: Path) -> None:
    """--continue-dir with --work-dir resumes a copy; the original stays failed and untouched."""
    pack, work = _first_run(tmp_path, "fail")
    original: dict[str, bytes] = {str(p): p.read_bytes() for p in work.rglob("*") if p.is_file()}
    copy: Path = tmp_path / "copy"

    proc = _resume(pack, work, tmp_path, answer="", extra=["--work-dir", str(copy)])

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {str(p): p.read_bytes() for p in work.rglob("*") if p.is_file()} == original
    assert read_state(copy)["work_dir"] == str(copy.resolve())
    assert statuses(copy) == ["created", "running", "failed", "running", "completed"]
    assert history_pairs(copy) <= spec_transitions()
