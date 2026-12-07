"""`dlab connect` and `dlab timeline`: observe a session (golden path G6)."""

import argparse
import sys
from pathlib import Path



# Note: Console must be created per-call (not module-level) so pytest capsys
# can capture output. Use _make_console() in command functions.
from dlab.timeline import run_timeline


def cmd_connect(args: argparse.Namespace) -> int:
    """
    Handle connect mode - TUI monitor for running or completed sessions.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success, non-zero for failure).
    """
    work_dir: Path = Path(args.work_dir).resolve()

    if not work_dir.exists():
        print(f"Error: Work directory not found: {work_dir}", file=sys.stderr)
        return 1

    logs_dir: Path = work_dir / "_opencode_logs"
    if not logs_dir.exists():
        print(f"Error: No logs directory found: {logs_dir}", file=sys.stderr)
        print("Make sure this is a valid dlab session directory.", file=sys.stderr)
        return 1

    # Non-interactive modes (for scripting/piping)
    if args.log_json:
        print("Error: --log-json mode is not yet implemented", file=sys.stderr)
        return 1

    if args.log:
        print("Error: --log mode is not yet implemented", file=sys.stderr)
        return 1

    # Interactive TUI mode (default)
    from dlab.tui import ConnectApp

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

