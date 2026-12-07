"""The one owner of opencode log parsing (ADR-0002, golden path G6).

opencode writes NDJSON: one JSON event per line, appended while the session runs.
dlab session logs also carry lines that are not JSON (``--log-level DEBUG`` output
merged in by ``2>&1``, ``[STDERR]`` lines from parallel instances). Everything that
reads these logs goes through this module:

- ``LogTail`` tails one file incrementally. It reads only the bytes appended since
  the last poll, keeps a partial trailing line buffered until its newline arrives,
  and parses each complete line exactly once. A line that is not a JSON object
  (garbage, truncated JSON, invalid UTF-8) becomes an explicit ``unparsed`` event
  instead of an exception. When the file shrinks or is replaced (inode change, size
  below the read offset, or a different head), the tail restarts from offset 0 and
  bumps its ``generation`` so callers can drop what they showed for the old file.
- ``SessionTail`` tails every ``*.log`` under a session's ``_opencode_logs``.
- ``iter_events`` reads a whole file once.

The tail's reader state machine is ``TRANSITIONS``. It is the projection of the
TLA+ spec ``golden/specs/logs/LogTail.tla`` onto its ``phase`` variable, and the
tail refuses any move outside it.
"""

import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

UNPARSED: str = "unparsed"
FINGERPRINT_BYTES: int = 64
MAX_TIMESTAMP_MS: int = 253402300799999  # 9999-12-31T23:59:59.999Z

SURROGATE_ESCAPE: re.Pattern[str] = re.compile(r"\\u[dD][89a-fA-F]")

PHASES: frozenset[str] = frozenset({"empty", "partial", "reset"})
TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    ("empty", "partial"),    # a read ends inside a line: its start is buffered
    ("partial", "empty"),    # the buffered line's newline arrives: it is delivered
    ("empty", "reset"),      # the file shrank or was replaced: restart at offset 0
    ("partial", "reset"),    # ditto; the buffered partial line is dropped, never delivered
    ("reset", "empty"),      # first read of the new file ends on a newline
    ("reset", "partial"),    # first read of the new file ends inside a line
})


@dataclass(frozen=True)
class LogRecord:
    """One complete line of a log file.

    Attributes
    ----------
    source : str
        Log source name (``main``, ``poet-parallel-run-1/instance-1``, ...).
    offset : int
        Byte offset of the line's first byte in the file (within its generation).
    generation : int
        0 for the file as first seen; bumped each time the file was truncated or replaced.
    parsed : bool
        True when the line is a JSON object; False for an ``unparsed`` event.
    event : dict[str, Any]
        The JSON object, or ``{"type": "unparsed", "text": ..., "error": ...}``.
    """

    source: str
    offset: int
    generation: int
    parsed: bool
    event: dict[str, Any]

    def to_json(self) -> dict[str, Any]:
        """Plain-dict form used by ``dlab connect --log-json``."""
        return {"source": self.source, "offset": self.offset, "generation": self.generation,
                "parsed": self.parsed, "event": self.event}


def parse_line(line: bytes) -> tuple[bool, dict[str, Any]] | None:
    """Parse one complete line (without its newline).

    Parameters
    ----------
    line : bytes
        Raw line bytes.

    Returns
    -------
    tuple[bool, dict[str, Any]] | None
        ``(True, obj)`` for a JSON object, ``(False, unparsed_event)`` for anything
        else, or None for a blank line (no event).
    """
    if not line.strip():
        return None
    try:
        text: str = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        return False, unparsed(line.decode("utf-8", "replace"), f"invalid UTF-8: {exc.reason}")
    try:
        obj: Any = json.loads(text)
    except (ValueError, RecursionError) as exc:
        return False, unparsed(text, f"not JSON: {exc}")
    if not isinstance(obj, dict):
        return False, unparsed(text, f"not a JSON object: {type(obj).__name__}")
    if SURROGATE_ESCAPE.search(text):
        obj = without_lone_surrogates(obj)
    return True, obj


def without_lone_surrogates(value: Any) -> Any:
    """Replace lone UTF-16 surrogates (valid JSON escapes, unprintable text) with U+FFFD.

    Parameters
    ----------
    value : Any
        A value decoded from JSON.

    Returns
    -------
    Any
        The same structure with every string safe to encode as UTF-8.
    """
    if isinstance(value, str):
        return value.encode("utf-8", "surrogatepass").decode("utf-8", "replace")
    if isinstance(value, list):
        return [without_lone_surrogates(v) for v in value]
    if isinstance(value, dict):
        return {without_lone_surrogates(k): without_lone_surrogates(v) for k, v in value.items()}
    return value


def unparsed(text: str, error: str) -> dict[str, Any]:
    """Build the explicit event for a line that is not a JSON object."""
    return {"type": UNPARSED, "text": text.rstrip("\r"), "error": error}


class LogTail:
    """Incremental, exactly-once reader of one NDJSON log file.

    Parameters
    ----------
    path : Path
        Log file. It may not exist yet.
    source : str | None
        Source name stamped on records (default: the file stem).
    """

    def __init__(self, path: Path, source: str | None = None) -> None:
        self.path: Path = path
        self.source: str = source if source is not None else path.stem
        self._pos: int = 0
        self._line_start: int = 0
        self._buf: bytearray = bytearray()
        self._head: bytes = b""
        self._inode: int | None = None
        self._generation: int = 0
        self._phase: str = "empty"

    @property
    def phase(self) -> str:
        """Reader state: ``empty``, ``partial`` or ``reset`` (see ``TRANSITIONS``)."""
        return self._phase

    @property
    def generation(self) -> int:
        """How many times the file was found truncated or replaced."""
        return self._generation

    @property
    def offset(self) -> int:
        """Bytes of the current file consumed so far (complete lines plus the buffered tail)."""
        return self._pos

    def _move(self, to: str) -> None:
        if to != self._phase and (self._phase, to) not in TRANSITIONS:
            raise ValueError(f"LogTail {self.path}: illegal reader move {self._phase} -> {to}. "
                             f"Fix: keep dlab/logs.py TRANSITIONS and golden/specs/logs/LogTail.tla in step.")
        self._phase = to

    def _restart(self) -> None:
        self._pos = 0
        self._line_start = 0
        self._buf.clear()
        self._head = b""
        self._generation += 1
        self._move("reset")

    def _replaced(self, fh: Any, st: os.stat_result) -> bool:
        if self._inode is None:
            return False
        if st.st_ino != self._inode or st.st_size < self._pos:
            return True
        if self._head:
            fh.seek(0)
            return fh.read(len(self._head)) != self._head
        return False

    def poll(self) -> list[LogRecord]:
        """Read what was appended since the last poll.

        Returns
        -------
        list[LogRecord]
            One record per newly completed non-blank line, in file order. A trailing
            line without its newline stays buffered for a later poll.
        """
        try:
            fh = open(self.path, "rb")
        except FileNotFoundError:
            return []
        with fh:
            st: os.stat_result = os.fstat(fh.fileno())
            if self._replaced(fh, st):
                self._restart()
            self._inode = st.st_ino
            fh.seek(self._pos)
            data: bytes = fh.read()
        if not data:
            return []
        self._pos += len(data)
        if len(self._head) < FINGERPRINT_BYTES:
            self._head += data[:FINGERPRINT_BYTES - len(self._head)]
        records: list[LogRecord] = []
        start: int = 0
        nl: int = data.find(b"\n")
        while nl >= 0:
            if self._buf:
                self._buf += data[start:nl]
                line: bytes = bytes(self._buf)
                self._buf.clear()
            else:
                line = data[start:nl]
            self._emit(line, records)
            start = nl + 1
            nl = data.find(b"\n", start)
        self._buf += data[start:]
        self._move("partial" if self._buf else "empty")
        return records

    def _emit(self, line: bytes, records: list[LogRecord]) -> None:
        offset: int = self._line_start
        self._line_start += len(line) + 1
        result = parse_line(line)
        if result is not None:
            records.append(LogRecord(self.source, offset, self._generation, result[0], result[1]))


def printable(text: str) -> str:
    """
    Escape control characters so log text cannot drive the terminal (ANSI escapes, CR).

    Parameters
    ----------
    text : str
        Text taken from a log.

    Returns
    -------
    str
        ``text`` with every non-printable character except tab shown as ``\\xNN``/``\\uNNNN``.
    """
    return "".join(c if c.isprintable() or c == "\t" else ascii(c)[1:-1] for c in text)


def source_name(logs_dir: Path, log_path: Path) -> str:
    """Source name of a log file: ``main`` or ``<run dir>/<stem>`` for nested logs."""
    rel: Path = log_path.relative_to(logs_dir)
    return f"{rel.parent.name}/{rel.stem}" if len(rel.parts) > 1 else rel.stem


class SessionTail:
    """Tail every ``*.log`` under a session's ``_opencode_logs`` directory.

    Parameters
    ----------
    logs_dir : Path
        The ``_opencode_logs`` directory. New log files are picked up on each poll.
    """

    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir: Path = logs_dir
        self._tails: dict[Path, LogTail] = {}

    def poll(self) -> list[LogRecord]:
        """Records appended to any log since the last poll, grouped by file."""
        records: list[LogRecord] = []
        for path in sorted(self.logs_dir.rglob("*.log")):
            if not path.is_file():
                continue
            tail: LogTail | None = self._tails.get(path)
            if tail is None:
                tail = self._tails[path] = LogTail(path, source_name(self.logs_dir, path))
            records.extend(tail.poll())
        return records


def iter_events(path: Path, source: str | None = None) -> Iterator[LogRecord]:
    """Every complete line of ``path`` as a record (empty if the file does not exist)."""
    yield from LogTail(path, source).poll()


def event_timestamp(event: dict[str, Any]) -> int | None:
    """The event's ``timestamp`` in ms when it is a plausible integer, else None."""
    ts: Any = event.get("timestamp")
    if isinstance(ts, int) and not isinstance(ts, bool) and 0 < ts <= MAX_TIMESTAMP_MS:
        return ts
    return None


def event_type(event: dict[str, Any]) -> str | None:
    """The event's ``type`` when it is a non-empty string, else None."""
    kind: Any = event.get("type")
    return kind if isinstance(kind, str) and kind else None


def dig(obj: Any, *keys: str, default: Any = None) -> Any:
    """Follow ``keys`` through nested dicts; return ``default`` if a key is missing,
    a level is not a dict, or the value's type differs from a non-None default."""
    for key in keys:
        if not isinstance(obj, dict) or key not in obj:
            return default
        obj = obj[key]
    if default is not None and not isinstance(obj, type(default)):
        return default
    return obj


class Completion:
    """Whether a log shows a finished run, fed one event at a time.

    A log is complete once it has an ``error`` event, or when its last
    ``step_finish`` has reason ``stop`` or ``error``. A running agent's last
    ``step_finish`` has reason ``tool-calls``.
    """

    def __init__(self) -> None:
        self.has_error: bool = False
        self.last_reason: str | None = None

    def feed(self, event: dict[str, Any]) -> None:
        """Account for one event."""
        kind: str | None = event_type(event)
        if kind == "error":
            self.has_error = True
        elif kind == "step_finish":
            self.last_reason = dig(event, "part", "reason", default="")

    @property
    def complete(self) -> bool:
        """True when the run this log records has finished."""
        return self.has_error or self.last_reason in ("stop", "error")


def completion_of(records: Iterable[LogRecord]) -> Completion:
    """Completion state after the given records."""
    state: Completion = Completion()
    for record in records:
        if record.parsed:
            state.feed(record.event)
    return state


def is_log_complete(log_path: Path) -> bool:
    """True when ``log_path`` exists and shows a finished run (see ``Completion``)."""
    return completion_of(iter_events(log_path)).complete
