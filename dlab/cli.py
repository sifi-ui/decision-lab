"""
Command-line interface for dlab.
"""

import argparse
import difflib
import os
import sys

from dlab.create_cli import cmd_create_dpack, cmd_create_parallel_agent
from dlab.install import WRAPPER_TEMPLATE, cmd_install
from dlab.observe_cli import cmd_connect, cmd_timeline
from dlab.run import _make_console, _run_with_log_spinner, cmd_run

__all__ = ["WRAPPER_TEMPLATE", "_make_console", "_run_with_log_spinner", "cmd_connect", "cmd_create_dpack",
           "cmd_create_parallel_agent", "cmd_install", "cmd_run", "cmd_timeline", "create_parser", "main"]


def create_parser() -> argparse.ArgumentParser:
    """
    Build argument parser with subcommands.

    Returns
    -------
    argparse.ArgumentParser
        Configured argument parser.
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="dlab",
        description="Run opencode in automated mode, sandboxed with Docker",
    )

    subparsers = parser.add_subparsers(dest="command", help="Commands")

    # Run mode (default) - no subcommand needed, uses main parser args
    parser.add_argument(
        "--dpack",
        metavar="PATH",
        help="Path to decision-pack config directory",
    )
    parser.add_argument(
        "--data",
        nargs="+",
        metavar="PATH",
        help="Data files or directory to copy into the workspace",
    )
    parser.add_argument(
        "--model",
        metavar="MODEL",
        help="Model to use (overrides default_model from config)",
    )
    parser.add_argument(
        "--prompt",
        metavar="TEXT",
        help="Prompt text for the agent",
    )
    parser.add_argument(
        "--prompt-file",
        metavar="PATH",
        help="Path to file containing prompt text",
    )
    parser.add_argument(
        "--work-dir",
        metavar="PATH",
        help="Explicit work directory path",
    )
    parser.add_argument(
        "--continue-dir",
        metavar="PATH",
        help="Continue an interrupted session from this work directory",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Force rebuild Docker image",
    )
    parser.add_argument(
        "--env-file",
        metavar="PATH",
        help="Path to environment file (passed to Docker container)",
    )
    parser.add_argument(
        "--no-sandboxing",
        action="store_true",
        help="Run opencode locally without Docker (no container isolation)",
    )

    # Install subcommand
    install_parser = subparsers.add_parser(
        "install",
        help="Install a decision-pack as a wrapper script",
    )
    install_parser.add_argument(
        "dpack_path",
        metavar="PATH",
        help="Path to decision-pack config directory",
    )
    install_parser.add_argument(
        "--bin-dir",
        metavar="PATH",
        default=os.path.expanduser("~/.local/bin"),
        help="Directory to install wrapper script (default: ~/.local/bin)",
    )

    # Connect subcommand
    connect_parser = subparsers.add_parser(
        "connect",
        help="Connect to a running or completed session (TUI monitor)",
    )
    connect_parser.add_argument(
        "work_dir",
        metavar="WORK_DIR",
        help="Path to session work directory",
    )
    connect_parser.add_argument(
        "--log",
        action="store_true",
        help="Show rich formatted log output",
    )
    connect_parser.add_argument(
        "--log-json",
        action="store_true",
        help="Show raw JSON log output",
    )

    # Create parallel agent subcommand
    create_pa_parser = subparsers.add_parser(
        "create-parallel-agent",
        help="Interactive wizard to create a parallel agent configuration",
    )
    create_pa_parser.add_argument(
        "dpack",
        metavar="DPACK_DIR",
        nargs="?",
        default=".",
        help="Path to decision-pack config directory (default: current directory)",
    )

    # Timeline subcommand
    timeline_parser = subparsers.add_parser(
        "timeline",
        help="Display execution timeline and Gantt chart for a session",
    )
    timeline_parser.add_argument(
        "work_dir",
        metavar="WORK_DIR",
        nargs="?",
        default=None,
        help="Path to session work directory (default: cwd if it has _opencode_logs)",
    )

    # Create decision-pack subcommand
    create_dpack_parser = subparsers.add_parser(
        "create-dpack",
        help="Interactive wizard to create a new decision-pack directory",
    )
    create_dpack_parser.add_argument(
        "output_dir",
        metavar="OUTPUT_DIR",
        nargs="?",
        default=".",
        help="Directory where the decision-pack will be created (default: current directory)",
    )

    return parser



def _suggest_corrections(unknown_args: list[str], parser: argparse.ArgumentParser) -> None:
    """
    Print fuzzy-match suggestions for unknown CLI arguments and exit.

    Parameters
    ----------
    unknown_args : list[str]
        Unrecognized arguments from parse_known_args.
    parser : argparse.ArgumentParser
        The argument parser (used to extract valid flags and subcommands).
    """
    valid_flags: list[str] = [
        opt
        for action in parser._actions
        for opt in action.option_strings
        if opt.startswith("--")
    ]
    valid_subcommands: list[str] = []
    for action in parser._subparsers._actions:
        if hasattr(action, "choices") and action.choices:
            valid_subcommands = list(action.choices.keys())
            break

    # Skip values that follow unknown flags (e.g., "out" after "--workdir out").
    # These aren't separate errors — they're the value of the preceding unknown flag.
    skip_next: bool = False
    for i, arg in enumerate(unknown_args):
        if skip_next:
            skip_next = False
            continue

        if arg.startswith("--"):
            matches: list[str] = difflib.get_close_matches(
                arg, valid_flags, n=1, cutoff=0.6,
            )
            if matches:
                print(f"Unknown argument: {arg}. Did you mean {matches[0]}?", file=sys.stderr)
            else:
                print(f"Unknown argument: {arg}", file=sys.stderr)
            # If next arg doesn't start with '-', it's likely this flag's value
            if i + 1 < len(unknown_args) and not unknown_args[i + 1].startswith("-"):
                skip_next = True
        elif not arg.startswith("-") and valid_subcommands:
            matches = difflib.get_close_matches(
                arg, valid_subcommands, n=1, cutoff=0.6,
            )
            if matches:
                print(f"Unknown command: {arg}. Did you mean {matches[0]}?", file=sys.stderr)
            else:
                print(f"Unknown argument: {arg}", file=sys.stderr)
        else:
            print(f"Unknown argument: {arg}", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    """
    Entry point for the CLI.
    """
    parser: argparse.ArgumentParser = create_parser()

    # Override argparse's error handler so misspelled subcommands don't produce
    # a generic "invalid choice" message before we can suggest corrections.
    # We collect bad subcommand values and merge them with unknown flags.
    import re

    class _BadSubcommand(Exception):
        """Raised when argparse detects an invalid subcommand choice."""
        def __init__(self, value: str) -> None:
            self.value = value

    original_error = parser.error

    def custom_error(message: str) -> None:
        match = re.search(r"invalid choice: '([^']+)'", message)
        if match:
            raise _BadSubcommand(match.group(1))
        original_error(message)

    parser.error = custom_error

    args: argparse.Namespace
    unknown: list[str]
    try:
        args, unknown = parser.parse_known_args()
    except _BadSubcommand as e:
        # Argparse caught a bad subcommand. This often happens when an unknown
        # flag's value (e.g., "out" from "--workdir out") gets interpreted as a
        # positional subcommand argument. Re-parse with subcommands disabled so
        # valid flags are recognized and only truly unknown flags remain.
        parser_no_sub: argparse.ArgumentParser = create_parser()
        # Remove subparsers action so positionals don't trigger subcommand matching
        parser_no_sub._subparsers._actions[:] = [
            a for a in parser_no_sub._subparsers._actions
            if not hasattr(a, "choices")
        ]
        _, unknown = parser_no_sub.parse_known_args()
        # The bad subcommand value was likely a flag's argument — don't report
        # it separately unless it looks like it was meant as a subcommand
        if e.value not in unknown:
            matches = difflib.get_close_matches(
                e.value,
                [c for a in parser._subparsers._actions
                 if hasattr(a, "choices") and a.choices
                 for c in a.choices.keys()],
                n=1, cutoff=0.6,
            )
            if matches:
                unknown.append(e.value)
        if unknown:
            _suggest_corrections(unknown, parser)
        else:
            # Nothing unknown after re-parse — the "bad subcommand" was just
            # a value trailing an unknown flag. Report the original error.
            original_error(f"argument command: invalid choice: '{e.value}'")

    if unknown:
        _suggest_corrections(unknown, parser)

    if args.command == "install":
        exit_code: int = cmd_install(args)
    elif args.command == "connect":
        exit_code = cmd_connect(args)
    elif args.command == "create-parallel-agent":
        exit_code = cmd_create_parallel_agent(args)
    elif args.command == "create-dpack":
        exit_code = cmd_create_dpack(args)
    elif args.command == "timeline":
        exit_code = cmd_timeline(args)
    elif args.dpack or args.data or args.prompt or args.prompt_file or args.continue_dir:
        exit_code = cmd_run(args)
    else:
        parser.print_help()
        exit_code = 0

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
