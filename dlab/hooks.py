"""Run a decision-pack's pre-run and post-run hook scripts inside the session container."""

from rich.console import Console

from dlab import names
from dlab.docker import exec_command

HOOKS_DIR_IN_CONTAINER: str = "/workspace/_hooks"


def hook_command(script: str) -> list[str]:
    """
    The argv that runs one hook script in the container.

    The script name is validated as a plain file name and passed to bash as a
    file argument, never as shell text.

    Parameters
    ----------
    script : str
        Hook script file name from config.yaml.

    Returns
    -------
    list[str]
        Command and arguments for ``docker exec``.

    Raises
    ------
    ValueError
        If the script name is not a plain file name.
    """
    return ["bash", f"{HOOKS_DIR_IN_CONTAINER}/{names.hook_script(script)}"]


def run_hooks(
    container_name: str,
    scripts: list[str],
    phase: str,
    console: Console,
    indent: str,
) -> int:
    """
    Run hook scripts in order, printing their output.

    A failing ``pre-run`` hook stops the sequence; a failing ``post-run`` hook
    is reported as a warning and the rest still run.

    Parameters
    ----------
    container_name : str
        Name of the running container.
    scripts : list[str]
        Script names (validated by ``dlab.config.normalize_hooks``).
    phase : str
        ``"pre-run"`` or ``"post-run"``.
    console : Console
        Rich console for output.
    indent : str
        Indentation prefix for output lines.

    Returns
    -------
    int
        Exit code of the failing pre-run hook, else 0.
    """
    for script in scripts:
        console.print(f"{indent}[cyan]{script}[/cyan]")
        code, out, err = exec_command(container_name, hook_command(script))
        for line in out.rstrip("\n").splitlines():
            console.print(f"{indent}  [dim]{line}[/dim]", markup=True, highlight=False)
        if err:
            console.print(f"{indent}  [red]{err.rstrip()}[/red]", highlight=False)
        if code != 0:
            if phase == "pre-run":
                console.print(f"{indent}[bold red]ERROR:[/bold red] {script} failed (exit {code})")
                return code
            console.print(f"{indent}[bold yellow]WARNING:[/bold yellow] {script} failed (exit {code})")
    return 0
