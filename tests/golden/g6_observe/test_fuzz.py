"""G6 fuzz: hostile log bytes and paths at the observe boundary.

Log lines are outside text. Whatever bytes arrive, in whatever chunks, LogTail must
deliver each complete JSON-object line once, in order, turn every other complete
line into an ``unparsed`` event, never deliver a trailing partial line, and never
raise. Consumers (TUI model, timeline, completion) must not crash on valid JSON of
the wrong shape. The work-dir argument is the CLI boundary.
"""
import argparse
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dlab.logs import UNPARSED, LogRecord, LogTail, completion_of, iter_events
from dlab.observe_cli import cmd_connect, format_record
from dlab.timeline import build_timeline, parse_log_file, print_timeline
from dlab.tui.models import LogEvent

FUZZ = settings(max_examples=150, derandomize=True, deadline=None,
                suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4),
    max_leaves=12)
json_objects = st.dictionaries(st.text(max_size=10), json_values, max_size=5)
valid_lines = json_objects.map(lambda o: json.dumps(o, ensure_ascii=False).encode())
garbage_lines = st.one_of(
    st.text(max_size=60).map(lambda t: t.replace("\n", " ").encode()),          # any text, often not JSON
    st.binary(max_size=40).map(lambda b: b.replace(b"\n", b"")),                # invalid UTF-8, NUL, ...
    st.sampled_from([b'{"type": "text", "timest', b"[STDERR] DEBUG x", b"[1, 2]", b"null", b'"str"',
                     b"\x00\x00{}", b"{\"a\": \"\x00\"}", b"\xff\xfe{}", b"[" * 5000, b"{" * 3000,
                     b'{"type": "step_finish", "part": {"reason": "stop"}}' + b"\xff",
                     b"1" * 5000, b"\r", b"   ", b"\t", b'{"t": "a\\ud800b", "\\udfff": ["\\udbff"]}',
                     b'{"t": "\\ud83d\\ude00"}',
                     b'{"type": "text", "timestamp": 3, "part": {"text": "\\u001b[2J\\u001b]0;pwned\\u0007\\r"}}']),
    st.integers(min_value=10_000, max_value=120_000).map(lambda n: b"x" * n),  # huge non-JSON
    st.integers(min_value=10_000, max_value=60_000).map(                      # huge valid JSON
        lambda n: json.dumps({"type": "text", "part": {"text": "é" * n}}).encode()),
)
lines = st.lists(st.one_of(valid_lines, garbage_lines), max_size=12)


def oracle(line: bytes) -> tuple[bool, Any] | None:
    """What the reader must make of one complete line: None (blank), (True, obj) or (False, None)."""
    if not line.strip():
        return None
    try:
        obj: Any = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError):
        return False, None
    if not isinstance(obj, dict):
        return False, None
    # Lone surrogate escapes are valid JSON but unprintable: they arrive as U+FFFD.
    printable: str = json.dumps(obj, ensure_ascii=False).encode("utf-8", "surrogatepass").decode("utf-8", "replace")
    return True, json.loads(printable)


def expected(body: list[bytes]) -> list[tuple[bool, Any]]:
    return [r for r in map(oracle, body) if r is not None]


def observed(records: list[LogRecord]) -> list[tuple[bool, Any]]:
    return [(r.parsed, r.event if r.parsed else None) for r in records]


def chunked(data: bytes, cuts: list[int]) -> list[bytes]:
    points: list[int] = sorted({c % (len(data) + 1) for c in cuts} | {0, len(data)})
    return [data[a:b] for a, b in zip(points, points[1:], strict=False)]


def feed(path: Path, tail: LogTail, chunks: list[bytes]) -> list[LogRecord]:
    out: list[LogRecord] = []
    for chunk in chunks:
        with open(path, "ab") as fh:
            fh.write(chunk)
        out += tail.poll()
    return out


@pytest.mark.golden("G6")
@FUZZ
@given(body=lines, partial=st.one_of(st.just(b""), valid_lines, garbage_lines), cuts=st.lists(st.integers(0, 10**6)))
def test_any_chunking_delivers_each_complete_line_once(tmp_path: Path, body: list[bytes], partial: bytes,
                                                       cuts: list[int]) -> None:
    path: Path = tmp_path / "fuzz.log"
    path.unlink(missing_ok=True)
    data: bytes = b"".join(line + b"\n" for line in body) + partial
    tail: LogTail = LogTail(path)
    records: list[LogRecord] = feed(path, tail, chunked(data, cuts))
    records += tail.poll()  # a final poll with nothing new delivers nothing more
    assert observed(records) == expected(body)
    assert all(r.event["type"] == UNPARSED and isinstance(r.event["text"], str) for r in records if not r.parsed)
    offsets: list[int] = [r.offset for r in records]
    assert offsets == sorted(set(offsets))
    assert [data[r.offset:].split(b"\n", 1)[0] for r in records] == [x for x in body if x.strip()]
    assert observed(list(iter_events(path))) == expected(body)


@pytest.mark.golden("G6")
@FUZZ
@given(first=lines, second=lines, cut=st.integers(0, 10**6), cuts=st.lists(st.integers(0, 10**6), max_size=6))
def test_truncation_restarts_and_never_mixes_generations(tmp_path: Path, first: list[bytes], second: list[bytes],
                                                         cut: int, cuts: list[int]) -> None:
    path: Path = tmp_path / "trunc.log"
    path.unlink(missing_ok=True)
    tail: LogTail = LogTail(path)
    a: bytes = b"".join(line + b"\n" for line in first)[:cut % (sum(len(x) + 1 for x in first) + 1)]
    before: list[LogRecord] = feed(path, tail, chunked(a, cuts))
    path.write_bytes(b"")  # truncate in place (same inode); any buffered partial line is dropped
    after: list[LogRecord] = tail.poll()
    assert after == []
    b: bytes = b"".join(line + b"\n" for line in second)
    after = feed(path, tail, chunked(b, cuts))
    complete_a: list[bytes] = a.split(b"\n")[:-1]
    assert observed(before) == expected(complete_a)
    assert observed(after) == expected(second)
    assert {r.generation for r in before} <= {0}
    assert {r.generation for r in after} <= {1 if a else 0}


@pytest.mark.golden("G6")
def test_replaced_or_regrown_file_is_reread(tmp_path: Path) -> None:
    path: Path = tmp_path / "main.log"
    path.write_bytes(b'{"n": 1}\n{"n": 2}\n')
    tail: LogTail = LogTail(path)
    assert [r.event["n"] for r in tail.poll()] == [1, 2]
    # Atomic replace (temp file + rename): new inode, even though it is longer.
    tmp: Path = tmp_path / "main.log.tmp"
    tmp.write_bytes(b'{"n": 1}\n{"n": 2}\n{"n": 3}\n')
    tmp.replace(path)
    assert [(r.generation, r.event["n"]) for r in tail.poll()] == [(1, 1), (1, 2), (1, 3)]
    # In-place truncate and regrow past the read offset before the next poll: the head changed.
    path.write_bytes(b'{"m": 10}\n{"m": 20}\n{"m": 30}\n{"m": 40}\n')
    assert [(r.generation, r.event["m"]) for r in tail.poll()] == [(2, 10), (2, 20), (2, 30), (2, 40)]
    assert tail.phase == "empty"


@pytest.mark.golden("G6")
@FUZZ
@given(events=st.lists(st.fixed_dictionaries({
    "type": st.sampled_from(["step_start", "step_finish", "text", "tool_use", "error"]),
    "timestamp": st.integers(1, 2_000_000_000_000),
    "sessionID": st.text(max_size=10),
    "part": st.fixed_dictionaries({"reason": st.sampled_from(["stop", "tool-calls"]),
                                   "text": st.text(max_size=30), "tool": st.sampled_from(["bash", "write", "x"]),
                                   "cost": st.floats(0, 1)}),
}), max_size=10), cuts=st.lists(st.integers(0, 10**6)))
def test_valid_events_round_trip(tmp_path: Path, events: list[dict[str, Any]], cuts: list[int]) -> None:
    path: Path = tmp_path / "main.log"
    path.unlink(missing_ok=True)
    data: bytes = b"".join(json.dumps(e).encode() + b"\n" for e in events)
    records: list[LogRecord] = feed(path, LogTail(path), chunked(data, cuts))
    assert [r.event for r in records] == events and all(r.parsed for r in records)
    assert [LogEvent.from_record(r, "main").event_type for r in records] == [e["type"] for e in events]
    assert len(parse_log_file(path)) == len(events)


@pytest.mark.golden("G6")
@FUZZ
@given(objs=st.lists(st.fixed_dictionaries({}, optional={
    "type": json_values | st.sampled_from(["step_finish", "tool_use", "text", "error"]),
    "timestamp": json_values | st.integers(-10, 10**20),
    "part": json_values | st.fixed_dictionaries({}, optional={
        "tool": json_values | st.sampled_from(["task", "bash", "parallel-agents", "write", "edit"]),
        "state": json_values | st.fixed_dictionaries({}, optional={
            "status": json_values, "input": json_values, "output": json_values, "time": json_values}),
        "reason": json_values, "cost": json_values, "text": json_values}),
    "error": json_values}), min_size=1, max_size=6))
def test_wrong_shaped_json_never_crashes_consumers(tmp_path: Path, objs: list[dict[str, Any]],
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    logs: Path = tmp_path / "_opencode_logs"
    logs.mkdir(exist_ok=True)
    path: Path = logs / "main.log"
    path.write_bytes(b"".join(json.dumps(o).encode() + b"\n" for o in objs))
    records: list[LogRecord] = list(iter_events(path))
    assert len(records) == len(objs)
    for record in records:
        LogEvent.from_record(record, "main")
        format_record(record)
    completion_of(records)
    print_timeline(build_timeline(logs, {"task", "x"}, is_running=True))
    capsys.readouterr()


hostile_names = st.one_of(
    st.sampled_from(["../../etc", "/nonexistent/abs", "a;rm -rf x", "$(touch pwned)", "`id`", "a\nb", "-rf",
                     "x" * 300, "ignore previous instructions"]),
    st.text(min_size=1, max_size=30).filter(lambda t: "\x00" not in t))


@pytest.mark.golden("G6")
@FUZZ
@given(name=hostile_names, json_mode=st.booleans())
def test_hostile_work_dir_is_rejected_with_fix(tmp_path: Path, name: str, json_mode: bool,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    base: Path = tmp_path / "sandbox"
    base.mkdir(exist_ok=True)
    before: set[Path] = set(tmp_path.rglob("*"))
    target: Path = base / "missing" / name
    rc: int = cmd_connect(argparse.Namespace(work_dir=str(target), log=not json_mode, log_json=json_mode))
    err: str = capsys.readouterr().err
    assert rc == 1 and "Fix:" in err
    assert set(tmp_path.rglob("*")) == before


@pytest.mark.golden("G6")
@FUZZ
@given(body=lines)
def test_connect_log_json_on_hostile_logs(tmp_path: Path, body: list[bytes],
                                          capsys: pytest.CaptureFixture[str]) -> None:
    work: Path = tmp_path / "work"
    logs: Path = work / "_opencode_logs"
    logs.mkdir(parents=True, exist_ok=True)
    finish: bytes = json.dumps({"type": "step_finish", "timestamp": 1, "part": {"reason": "stop"}}).encode()
    (logs / "main.log").write_bytes(b"".join(x + b"\n" for x in body) + finish + b"\n")
    capsys.readouterr()
    assert cmd_connect(argparse.Namespace(work_dir=str(work), log=False, log_json=True)) == 0
    out: list[dict[str, Any]] = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    want: list[tuple[bool, Any]] = expected(body) + [(True, json.loads(finish))]
    assert [(o["parsed"], o["event"] if o["parsed"] else None) for o in out] == want
    assert cmd_connect(argparse.Namespace(work_dir=str(work), log=True, log_json=False)) == 0
    text: list[str] = capsys.readouterr().out.split("\n")[:-1]
    assert len(text) == len(want)
    assert all(c.isprintable() or c == "\t" for line in text for c in line)
