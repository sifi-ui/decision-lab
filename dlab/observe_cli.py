"""`dlab connect` and `dlab timeline`: observe a session (golden path G6)."""

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from dlab.logs import Completion, LogRecord, SessionTail, event_timestamp, printable
from dlab.timeline import run_timeline
from dlab.tui.models import LogEvent

POLL_INTERVAL_S: float = 0.2


def follow_session(logs_dir: Path, emit: Callable[[LogRecord], None],
                   interval: float = POLL_INTERVAL_S) -> None:
    """
    Stream every log record of a session to ``emit`` until the session ends.

    Each complete line of every ``*.log`` under ``logs_dir`` is emitted exactly once,
    in file order. The stream ends at the first poll that finds nothing new after
    ``main.log`` shows a finished run (its last ``step_finish`` reason is ``stop`` or
    ``error``, or it has an ``error`` event). For a finished session this is a single
    pass; for a running one it follows until the run ends. A session whose main log
    never finishes (for example a killed container) is followed until interrupted.

    Parameters
    ----------
    logs_dir : Path
        The session's ``_opencode_logs`` directory.
    emit : Callable[[LogRecord], None]
        Called once per record.
    interval : float
        Seconds to wait between polls that found nothing new.
    """
    tail: SessionTail = SessionTail(logs_dir)
    main: Completion = Completion()
    main_generation: int = 0
    while True:
        records: list[LogRecord] = tail.poll()
        for record in records:
            if record.source == "main":
                if record.generation != main_generation:
                    main, main_generation = Completion(), record.generation
                if record.parsed:
                    main.feed(record.event)
            emit(record)
        if not records:
            if main.complete:
                return
            time.sleep(interval)


def format_record(record: LogRecord) -> str:
    """
    One plain-text line for ``dlab connect --log``.

    Parameters
    ----------
    record : LogRecord
        Record to format.

    Returns
    -------
    str
        ``HH:MM:SS.mmm  source  type  first line of the description``, with
        control characters escaped.
    """
    event: LogEvent = LogEvent.from_record(record, record.source)
    ts: int | None = event_timestamp(record.event) if record.parsed else None
    clock: str = datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S.%f")[:-3] if ts else "--:--:--.---"
    first: str = event.description.split("\n", 1)[0]
    return printable(f"{clock}  {record.source}  {event.event_type}  {first}")


def cmd_connect(args: argparse.Namespace) -> int:
    """
    Handle connect mode: TUI monitor, or a plain/JSON event stream.

    ``--log`` prints one text line per event; ``--log-json`` prints one JSON object
    per event (``source``, ``offset``, ``generation``, ``parsed``, ``event``). Both
    follow the session until it ends (see ``follow_session``).

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success, 1 for a bad work dir, 130 when interrupted).
    """
    work_dir: Path = Path(args.work_dir).resolve()

    if not work_dir.exists():
        print(f"Error: Work directory not found: {work_dir}. "
              f"Fix: pass the session work dir (e.g. dlab-<dpack>-workdir-001).", file=sys.stderr)
        return 1

    logs_dir: Path = work_dir / "_opencode_logs"
    if not logs_dir.exists():
        print(f"Error: No logs directory found: {logs_dir}. "
              f"Fix: pass a dlab session work dir; it has an _opencode_logs directory.", file=sys.stderr)
        return 1

    # Non-interactive modes (for scripting/piping)
    if args.log_json or args.log:
        def emit(record: LogRecord) -> None:
            line: str = (json.dumps(record.to_json(), default=str) if args.log_json
                         else format_record(record))
            print(line, flush=True)

        try:
            follow_session(logs_dir, emit)
        except KeyboardInterrupt:
            return 130
        except BrokenPipeError:
            sys.stderr.close()
            return 0
        return 0

    # Interactive TUI mode (default). Imported here so other commands do not load Textual.
    from dlab.tui.app import ConnectApp

    app = ConnectApp(work_dir)
    app.run()
    return 0


def cmd_timeline(args: argparse.Namespace) -> int:
    """
    Handle timeline mode - display execution timeline for a session.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success, non-zero for failure).
    """
    work_dir: Path | None = Path(args.work_dir) if args.work_dir else None
    return run_timeline(work_dir)
