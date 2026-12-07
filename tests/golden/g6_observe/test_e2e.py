"""G6 end to end: observe a live session with `dlab connect` and `dlab timeline`.

A session work dir is seeded in the layout dlab writes (``_opencode_logs/main.log``
plus ``<agent>-parallel-run-<ts>/instance-N.log``). The NDJSON comes from running the
fake ``opencode`` as a real subprocess. A writer process then appends those bytes in
odd-sized chunks, mixed with DEBUG/[STDERR] noise, malformed lines and two distinct
events that share a timestamp, while ``python -m dlab.cli connect --log-json`` and
``python -m dlab.cli timeline`` run as real subprocesses. The main log's final
``step_finish`` (reason ``stop``) is written last, which ends the stream.
"""
import asyncio
import base64
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from dlab.logs import TRANSITIONS, LogRecord, LogTail
from dlab.tui.app import ConnectApp, clip_file
from dlab.tui.widgets.agent_list import AgentListItem, AgentSelector
from golden import tlc

ROOT: Path = Path(__file__).resolve().parents[3]
TLA: Path = ROOT / "golden" / "specs" / "logs" / "LogTail.tla"
CFG: Path = ROOT / "golden" / "specs" / "logs" / "LogTail.cfg"
RUN_DIR: str = "poet-parallel-run-1769011747728"
NOISE: list[bytes] = [
    b"not json at all",
    b'{"type": "text", "timestamp": 17, "part": {"te',   # truncated JSON
    b"\xff\xfe invalid utf-8 \x00 with NUL",
    b"[1, 2, 3]",
]
WRITER: str = """
import base64, json, sys, time
plan = json.load(open(sys.argv[1]))
for path, chunk, pause in plan:
    with open(path, "ab") as fh:
        fh.write(base64.b64decode(chunk))
    time.sleep(pause)
"""


def opencode_stream(cwd: Path, prompt: str, model: str, merge_stderr: bool) -> bytes:
    """Run the fake opencode the way dlab does and return what lands in the log."""
    cwd.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(["opencode", "run", "--format", "json", "--log-level", "DEBUG", "--model", model, prompt],
                          cwd=cwd, capture_output=True, check=True)
    if merge_stderr:                                   # local/docker: `2>&1 | tee main.log`
        return proc.stderr + proc.stdout
    return proc.stdout + b"[STDERR] " + proc.stderr    # parallel-agents.ts prefixes stderr chunks


def same_timestamp_pair(stream: bytes) -> bytes:
    """Two distinct real events from ``stream`` re-stamped with one shared timestamp."""
    events: list[dict[str, Any]] = [json.loads(x) for x in stream.splitlines() if x.startswith(b"{")]
    a, b = dict(events[0]), dict(events[-1])
    a["timestamp"] = b["timestamp"] = 1769011750000
    return json.dumps(a).encode() + b"\n" + json.dumps(b).encode() + b"\n"


def complete_lines(data: bytes) -> list[bytes]:
    return [x for x in data.split(b"\n")[:-1] if x.strip()]


def oracle(line: bytes) -> tuple[bool, Any]:
    try:
        obj: Any = json.loads(line.decode("utf-8"))
    except ValueError:
        return False, None
    return (True, obj) if isinstance(obj, dict) else (False, None)


@pytest.fixture
def session(tmp_path: Path, fake_opencode: Path) -> dict[str, Any]:
    """Seed the work dir and the writer's plan; return what each log will contain."""
    work: Path = tmp_path / "dlab-poem-workdir-001"
    logs: Path = work / "_opencode_logs"
    (logs / RUN_DIR).mkdir(parents=True)
    (work / ".opencode" / "agents").mkdir(parents=True)
    (work / ".opencode" / "agents" / "poet.md").write_text("---\ndescription: poet\n---\nWrite poems.\n")
    (work / ".opencode" / "opencode.json").write_text(json.dumps({"default_agent": "poet"}))

    main_stream: bytes = opencode_stream(work, "orchestrate the poets", "anthropic/claude-x", True)
    main_lines: list[bytes] = main_stream.splitlines(keepends=True)
    assert b'"reason": "stop"' in main_lines[-1]
    contents: dict[str, bytes] = {
        "main": b"".join(main_lines[:-1]) + NOISE[0] + b"\n",
        f"{RUN_DIR}/instance-1": opencode_stream(work / "parallel" / "i1", "write summary.md", "m/one", False)
        + NOISE[1] + b"\n" + NOISE[2] + b"\n",
        f"{RUN_DIR}/instance-2": opencode_stream(work / "parallel" / "i2", "write summary.md", "m/two", False)
        + NOISE[3] + b"\n",
    }
    contents[f"{RUN_DIR}/instance-2"] += same_timestamp_pair(contents[f"{RUN_DIR}/instance-2"])
    last: bytes = main_lines[-1]

    rng: random.Random = random.Random(606)
    queues: dict[str, list[bytes]] = {}
    for source, data in contents.items():
        chunks: list[bytes] = []
        i: int = 0
        while i < len(data):
            n: int = rng.choice([1, 2, 3, 5, 7, 11, 13, 29, 61, 97])
            chunks.append(data[i:i + n])
            i += n
        queues[source] = chunks
    plan: list[tuple[str, str, float]] = []
    while any(queues.values()):
        source = rng.choice([s for s, q in queues.items() if q])
        plan.append((str(logs / f"{source}.log"), base64.b64encode(queues[source].pop(0)).decode(),
                     rng.choice([0.0, 0.0, 0.002, 0.01])))
    plan.append((str(logs / "main.log"), base64.b64encode(last).decode(), 0.0))
    contents["main"] += last
    plan_file: Path = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(plan))
    return {"work": work, "logs": logs, "contents": contents, "plan": plan_file}


def cli(*args: str, **kw: Any) -> subprocess.Popen[str]:
    env: dict[str, str] = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.Popen([sys.executable, "-m", "dlab.cli", *args], cwd=ROOT, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


@pytest.mark.golden("G6")
@pytest.mark.requires("java")
def test_connect_and_timeline_follow_a_live_session(session: dict[str, Any]) -> None:
    work: Path = session["work"]
    logs: Path = session["logs"]
    contents: dict[str, bytes] = session["contents"]

    connect = cli("connect", str(work), "--log-json")
    writer = subprocess.Popen([sys.executable, "-c", WRITER, str(session["plan"])])

    # While the writer runs: an in-process tail records its reader phases, and the
    # timeline is rendered repeatedly on half-written logs.
    tails: dict[str, LogTail] = {}
    seen: dict[str, list[LogRecord]] = {s: [] for s in contents}
    phases: dict[str, list[str]] = {s: ["empty"] for s in contents}
    timelines: int = 0
    deadline: float = time.monotonic() + 60
    while writer.poll() is None and time.monotonic() < deadline:
        for source in contents:
            tail = tails.setdefault(source, LogTail(logs / f"{source}.log", source))
            seen[source] += tail.poll()
            if tail.phase != phases[source][-1]:
                phases[source].append(tail.phase)
        if timelines < 3:
            tl = cli("timeline", str(work))
            out, err = tl.communicate(timeout=30)
            assert "Traceback" not in err, err
            assert tl.returncode in (0, 1), err
            timelines += 1
    assert writer.wait(timeout=60) == 0
    out, err = connect.communicate(timeout=60)
    assert connect.returncode == 0, err
    assert "Traceback" not in err

    # Every complete line exactly once, in order, per log; malformed lines as `unparsed`.
    records: list[dict[str, Any]] = [json.loads(x) for x in out.splitlines()]
    for source, data in contents.items():
        lines: list[bytes] = complete_lines(data)
        got: list[dict[str, Any]] = [r for r in records if r["source"] == source]
        assert [(r["parsed"], r["event"] if r["parsed"] else None) for r in got] == [oracle(x) for x in lines]
        assert [data[r["offset"]:].split(b"\n", 1)[0] for r in got] == lines
        assert {r["generation"] for r in got} == {0}
        mine: list[LogRecord] = seen[source] + tails[source].poll()
        assert len(mine) == len(got)
        for tail_record, r in zip(mine, got, strict=True):
            assert (tail_record.offset, tail_record.parsed) == (r["offset"], r["parsed"])
    unparsed: list[str] = [r["event"]["text"] for r in records if not r["parsed"]]
    assert "not json at all" in unparsed and any(t.startswith("[STDERR]") for t in unparsed)
    assert any(t.startswith("DEBUG fake opencode") for t in unparsed)
    shared: list[dict[str, Any]] = [r["event"] for r in records if r["parsed"]
                                    and r["event"].get("timestamp") == 1769011750000]
    assert len(shared) == 2 and shared[0] != shared[1]
    main_records: list[dict[str, Any]] = [r for r in records if r["source"] == "main"]
    assert main_records[-1]["event"]["part"]["reason"] == "stop"  # the stream ended only after the run did

    # Recorded reader phases of the real run are spec transitions.
    spec: set[tuple[str, str]] = tlc.transitions(TLA, CFG, "phase")
    assert spec == TRANSITIONS
    steps: set[tuple[str, str]] = {(a, b) for h in phases.values() for a, b in zip(h, h[1:], strict=False)}
    assert steps <= spec and ("empty", "partial") in steps and ("partial", "empty") in steps

    # The finished session's timeline renders every source.
    tl = cli("timeline", str(work))
    out, err = tl.communicate(timeout=30)
    assert tl.returncode == 0, err
    for needle in ("LOG FILE SUMMARIES", "EXECUTION GANTT", "main:", f"{RUN_DIR}/instance-1:",
                   f"{RUN_DIR}/instance-2:", "Tool: write (completed) - summary.md"):
        assert needle in out
    assert "[JOB RUNNING]" not in out

    # Plain text mode: one line per event, single pass on a finished session.
    plain = cli("connect", str(work), "--log")
    out, err = plain.communicate(timeout=30)
    assert plain.returncode == 0, err
    assert len(out.splitlines()) == len(records)
    assert "unparsed  not json at all" in out


@pytest.mark.golden("G6")
def test_timeline_on_logs_without_complete_events(tmp_path: Path) -> None:
    logs: Path = tmp_path / "work" / "_opencode_logs"
    logs.mkdir(parents=True)
    (logs / "main.log").write_bytes(b"DEBUG starting\n" + b'{"type": "step_start", "timestamp": 1769')
    tl = cli("timeline", str(tmp_path / "work"))
    out, err = tl.communicate(timeout=30)
    assert tl.returncode == 0, err
    assert "No timeline events yet" in out


@pytest.mark.golden("G6")
def test_tui_loads_session_and_shows_agents(session: dict[str, Any], tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    writer = subprocess.run([sys.executable, "-c", WRITER, str(session["plan"])], check=True)
    assert writer.returncode == 0
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    instance: str = f"{RUN_DIR}/instance-2"

    async def drive() -> tuple[list[str], dict[str, int], bool, int]:
        app: ConnectApp = ConnectApp(session["work"])
        async with app.run_test() as pilot:
            await pilot.pause()
            selector: AgentSelector = app.query_one("#agent-selector", AgentSelector)
            shown: list[str] = [c.agent_name for c in selector.children if isinstance(c, AgentListItem)]
            counts: dict[str, int] = {name: len(a.events) for name, a in app._state.agents.items()}
            app.action_flush_clip()
            return shown, counts, app._state.is_job_running, len(app._state.agents[instance].events)

    shown, counts, running, n_instance = asyncio.run(drive())
    assert set(shown) == {"main-poet", f"{RUN_DIR}/instance-1", instance}
    assert not running
    parsed: int = sum(oracle(x)[0] for x in complete_lines(session["contents"][instance]))
    # instance-2: every parsed event (both same-timestamp events included) plus grouped unparsed lines
    assert parsed < n_instance <= len(complete_lines(session["contents"][instance]))
    assert all(v > 0 for v in counts.values())
    assert clip_file().read_text() == "" and clip_file().is_relative_to(tmp_path / "cache")
