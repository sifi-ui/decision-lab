"""`dlab create-dpack` and `dlab create-parallel-agent` wizards (golden path G4)."""

import argparse
import sys
from pathlib import Path

from rich.console import Console


# Note: Console must be created per-call (not module-level) so pytest capsys
# can capture output. Use _make_console() in command functions.


def cmd_create_dpack(args: argparse.Namespace) -> int:
    """
    Handle create-dpack mode - launch TUI wizard.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success).
    """
    from dlab.create_dpack_wizard import CreateDpackApp

    output_dir: str = getattr(args, "output_dir", ".")
    app: CreateDpackApp = CreateDpackApp(output_dir)
    app.run()
    return 0



def cmd_create_parallel_agent(args: argparse.Namespace) -> int:
    """
    Launch TUI wizard for creating a parallel agent configuration.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success).
    """

    from dlab.config import list_config_issues
    from dlab.create_parallel_agent_wizard import CreateParallelAgentApp

    dpack: str = getattr(args, "dpack", ".")
    is_default: bool = dpack == "."
    resolved: str = str(Path(dpack).resolve())

    issues: list[str] = list_config_issues(dpack)
    if issues:
        console: Console = Console(highlight=False)
        if is_default:
            console.print("[yellow]No decision-pack directory provided, checking current directory...[/yellow]")
        console.print(f"[red]{resolved} is not a valid decision-pack directory:[/red]")
        for issue in issues:
            console.print(f"  [dim]- {issue}[/dim]")
        if is_default:
            console.print()
            console.print("Usage: [bold]dlab create-parallel-agent <dpack-dir>[/bold]")
        return 1

    try:
        app: CreateParallelAgentApp = CreateParallelAgentApp(dpack)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    app.run()

    if app.created_files:
        console: Console = Console(highlight=False)
        console.print("[bold green]Created:[/bold green]")
        for f in app.created_files:
            console.print(f"  {f}")
    return 0

