"""Run and resume a decision-pack session (golden paths G1, G2)."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time as _time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from rich.console import Console
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.spinner import Spinner
from rich.text import Text

from dlab import envfile, names
from dlab.config import load_dpack_config
from dlab.docker import (
    build_image,
    count_dangling_images,
    exec_command,
    needs_rebuild,
    run_opencode,
    start_container,
    stop_container,
)
from dlab.hooks import run_hooks
from dlab.local import (
    build_local_env,
    build_local_prompt,
    copy_docker_dir,
    is_docker_available,
    run_opencode_local,
)
from dlab.model_fallback import preflight_check
from dlab.session import (
    LOGS_DIR,
    Status,
    advance,
    copy_hook_scripts,
    create_session,
    load_state,
    recover_if_crashed,
    save_state,
    setup_opencode_config,
    validate_resume,
)

# Note: Console must be created per-call (not module-level) so pytest capsys
# can capture output. Use _make_console() in command functions.
INDENT: str = "      "  # 6-space indent for content under phase labels


def _make_console() -> Console:
    """Create a Console that writes to current sys.stdout (for testability)."""
    return Console(highlight=False)


def _run_with_log_spinner(
    console: Console,
    indent: str,
    logs_dir: Path,
    run_fn: Callable[[], tuple[int, str, str]],
) -> tuple[int, str, str]:
    """
    Run a blocking function while showing a spinner with log entry count.

    Monitors all .log files in logs_dir (recursively) in a background
    thread and updates a Rich spinner inline with the total line count.

    Parameters
    ----------
    console : Console
        Rich console for output.
    indent : str
        Indentation prefix for the spinner text.
    logs_dir : Path
        Directory containing log files (searched recursively).
    run_fn : Callable
        Blocking function that returns (exit_code, stdout, stderr).

    Returns
    -------
    tuple[int, str, str]
        (exit_code, stdout, stderr) from run_fn.
    """
    line_count: int = 0
    running: bool = True
    spinner: Spinner = Spinner("dots", style="dim")

    def _count_lines() -> None:
        nonlocal line_count
        while running:
            try:
                total: int = 0
                for log_file in logs_dir.rglob("*.log"):
                    try:
                        total += sum(1 for _ in open(log_file))
                    except (IOError, OSError):
                        pass
                line_count = total
            except (IOError, OSError):
                pass
            _time.sleep(0.5)

    counter = threading.Thread(target=_count_lines, daemon=True)
    counter.start()

    def _make_renderable() -> Text:
        text = Text(indent)
        text.append_text(spinner.render(_time.time()))
        text.append(f" » {line_count} ", style="dim")
        text.append("msgs", style="#555555")
        return text

    with Live(_make_renderable(), console=console, refresh_per_second=10, transient=True) as live:
        def _tick() -> None:
            while running:
                live.update(_make_renderable())
                _time.sleep(0.1)

        ticker = threading.Thread(target=_tick, daemon=True)
        ticker.start()

        try:
            result = run_fn()
        finally:
            running = False

    return result



def _fail(message: str) -> int:
    """Print an error to stderr and return exit code 1."""
    print(f"Error: {message}", file=sys.stderr)
    return 1


def _read_inputs(args: argparse.Namespace, config: dict[str, Any]) -> tuple[str, str]:
    """
    Validate every user input of a run before anything is created or changed.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments (``env_file`` already defaulted).
    config : dict[str, Any]
        Loaded decision-pack configuration.

    Returns
    -------
    tuple[str, str]
        ``(prompt, model)``.

    Raises
    ------
    ValueError
        On any invalid input; the message ends with ``Fix:``.
    """
    continue_mode: bool = bool(args.continue_dir)
    if continue_mode:
        if args.data:
            raise ValueError("Cannot use --data with --continue-dir. "
                             "Fix: drop --data; the work directory already holds its data.")
    else:
        if config.get("requires_data", True) and not args.data:
            raise ValueError("--data is required (or use --continue-dir to resume). "
                             "Fix: pass --data <file or directory>.")
        for data_path in args.data or []:
            if not Path(data_path).exists():
                raise ValueError(f"Data path does not exist: {data_path}. Fix: pass an existing file or directory.")

    if config.get("requires_prompt", True) and not args.prompt and not args.prompt_file:
        raise ValueError("--prompt or --prompt-file is required. Fix: pass one of them.")
    if args.prompt and args.prompt_file:
        raise ValueError("Cannot specify both --prompt and --prompt-file. Fix: pass only one.")

    prompt: str = args.prompt or ""
    if args.prompt_file:
        prompt_path: Path = Path(args.prompt_file)
        if not prompt_path.is_file():
            raise ValueError(f"Prompt file not found: {args.prompt_file}. Fix: pass an existing file.")
        prompt = prompt_path.read_text(encoding="utf-8")
    if "\x00" in prompt:
        raise ValueError("Prompt contains a NUL byte, which cannot be passed to a process. "
                         "Fix: remove it from the prompt.")

    model: str = names.model_id(args.model or config["default_model"])

    if args.env_file:
        if not Path(args.env_file).is_file():
            raise ValueError(f"Environment file not found: {args.env_file}. Fix: pass an existing .env file.")
        envfile.load(args.env_file)

    if continue_mode:
        validate_resume(args.continue_dir, config["name"])
        if args.work_dir and Path(args.work_dir).exists():
            raise ValueError(f"Work directory already exists: {args.work_dir}. "
                             f"Fix: choose a new --work-dir to copy the session into, or drop it to resume in place.")

    if not getattr(args, "no_sandboxing", False):
        target: str | None = args.work_dir or args.continue_dir
        if target:
            names.container_name(Path(target).resolve().name)
    return prompt, model


def _prepare_resume(args: argparse.Namespace, config: dict[str, Any], model: str) -> str | None:
    """
    Prepare a validated --continue-dir for another run.

    Copies it to --work-dir if given (otherwise asks for confirmation), marks
    a crashed run as interrupted, and refreshes ``.opencode/`` and ``_hooks/``
    from the decision-pack. State and logs are kept.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.
    config : dict[str, Any]
        Loaded decision-pack configuration.
    model : str
        Orchestrator model.

    Returns
    -------
    str | None
        The work directory to run in, or None if the user declined.
    """
    continue_dir: Path = Path(args.continue_dir).resolve()
    if args.work_dir:
        work_path: Path = Path(args.work_dir).resolve()
        shutil.copytree(continue_dir, work_path, symlinks=True)
        state: dict[str, Any] = load_state(work_path)
        state["work_dir"] = str(work_path)
        save_state(work_path, state)
        print(f"Copied {continue_dir} to {work_path}")
    else:
        work_path = continue_dir
        print(f"Will continue session in: {work_path}")
        try:
            confirm: str = input("Continue? [y/N]: ").strip().lower()
        except EOFError:
            confirm = ""
        if confirm != "y":
            print("Aborted.")
            return None

    recover_if_crashed(work_path)
    # Agent prompts and hooks may have changed in the decision-pack: refresh them atomically.
    setup_opencode_config(config["config_dir"], str(work_path), model, args.env_file,
                          getattr(args, "no_sandboxing", False))
    copy_hook_scripts(config, str(work_path))
    return str(work_path)


def _settle(work_dir: str, exit_code: int, interrupted: bool) -> None:
    """
    Record how a run ended in the session state.

    Parameters
    ----------
    work_dir : str
        Session work directory.
    exit_code : int
        Exit code of the run.
    interrupted : bool
        True if the run was stopped by SIGINT/SIGTERM.
    """
    status: str = load_state(work_dir)["status"]
    if status not in (Status.CREATED.value, Status.RUNNING.value):
        return
    if interrupted:
        target: str = Status.INTERRUPTED.value
    elif exit_code == 0 and status == Status.RUNNING.value:
        target = Status.COMPLETED.value
    else:
        target = Status.FAILED.value
    advance(work_dir, target, {"exit_code": exit_code, "pid": None})


def _start(work_dir: str) -> None:
    """Mark the session running in this process."""
    advance(work_dir, Status.RUNNING.value, {"pid": os.getpid()})


@contextmanager
def _signals_interrupt() -> Iterator[None]:
    """Turn SIGTERM (and SIGINT) into KeyboardInterrupt so cleanup and state updates run."""
    def handler(signum: int, frame: Any) -> None:
        raise KeyboardInterrupt

    original_int = signal.signal(signal.SIGINT, handler)
    original_term = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, original_int)
        signal.signal(signal.SIGTERM, original_term)


def _monitor_hint(console: Console, work_dir: str) -> None:
    """Print the panel telling the user how to watch the run."""
    hint_text: Text = Text()
    hint_text.append("dlab connect ", style="bold")
    hint_text.append(work_dir, style="dim")
    hint_text.append("\n  Live-monitor the run\n\n")
    hint_text.append("dlab timeline ", style="bold")
    hint_text.append(work_dir, style="dim")
    hint_text.append("\n  View execution timeline after the run")
    panel: Panel = Panel(hint_text, title="[dim]Monitoring[/dim]", border_style="dim", expand=False, padding=(0, 1))
    console.print(Padding(panel, (0, 0, 0, 6)))


def _run_local(
    args: argparse.Namespace,
    config: dict[str, Any],
    work_dir: str,
    prompt: str,
    model: str,
    console: Console,
    next_step: Callable[[str], str],
) -> int:
    """
    Run opencode on the host (--no-sandboxing).

    Returns
    -------
    int
        opencode's exit code.
    """
    console.print(next_step("Setting up local environment"))
    copy_docker_dir(config["config_dir"], work_dir)
    console.print(f"{INDENT}[dim]Copied docker/ to _docker/[/dim]")
    local_env: dict[str, str] = build_local_env(env_file=args.env_file)
    local_prompt: str = build_local_prompt(prompt, config)
    console.print(f"{INDENT}[green]Ready[/green]")

    console.print(next_step("Running agent ..."))
    _monitor_hint(console, work_dir)
    _start(work_dir)
    exit_code, _, stderr = _run_with_log_spinner(
        console, INDENT, Path(work_dir) / LOGS_DIR,
        lambda: run_opencode_local(work_dir, local_prompt, model, local_env),
    )
    if stderr:
        console.print(f"{INDENT}[red]{stderr}[/red]", highlight=False)
    return exit_code


def _build_image_with_spinner(config: dict[str, Any], image_name: str, console: Console) -> None:
    """Build the decision-pack image, showing a spinner with the build line count."""
    build_line_count: int = 0
    build_spinner: Spinner = Spinner("dots", style="dim")
    build_running: bool = True

    def _build_renderable() -> Text:
        text = Text(INDENT)
        text.append_text(build_spinner.render(_time.time()))
        text.append(f" » {build_line_count} ", style="dim")
        text.append("msgs", style="#555555")
        return text

    with Live(_build_renderable(), console=console, refresh_per_second=10, transient=True) as build_live:
        def _build_tick() -> None:
            while build_running:
                build_live.update(_build_renderable())
                _time.sleep(0.1)

        threading.Thread(target=_build_tick, daemon=True).start()

        def _on_build_output(line: str) -> None:
            nonlocal build_line_count
            build_line_count += 1

        try:
            build_image(config["config_dir"], image_name, config["opencode_version"], on_output=_on_build_output)
        finally:
            build_running = False


def _run_docker(
    args: argparse.Namespace,
    config: dict[str, Any],
    work_dir: str,
    prompt: str,
    model: str,
    console: Console,
    next_step: Callable[[str], str],
) -> int:
    """
    Run opencode in the decision-pack's container, with pre-run and post-run hooks.

    Returns
    -------
    int
        Exit code: a failing pre-run hook's, else opencode's.
    """
    image_name: str = config["docker_image_name"]
    container_name: str = names.container_name(Path(work_dir).name)
    hooks: dict[str, list[str]] = config["hooks"]

    if getattr(args, "rebuild", False):
        should_rebuild, rebuild_reason = True, "--rebuild flag passed"
    else:
        should_rebuild, rebuild_reason = needs_rebuild(config["config_dir"], image_name, config["opencode_version"])

    console.print(next_step("Setting up environment"))
    if should_rebuild:
        console.print(f"{INDENT}[yellow]Building image:[/yellow] {image_name}")
        console.print(f"{INDENT}[dim]Reason: {rebuild_reason}[/dim]")
        console.print(f"{INDENT}[dim]opencode version: {config['opencode_version']}[/dim]")
        try:
            _build_image_with_spinner(config, image_name, console)
        except ValueError as e:
            console.print(f"{INDENT}[bold red]Error:[/bold red] {e}", highlight=False)
            return 1
        console.print(f"{INDENT}[green]Image built.[/green]")
    else:
        console.print(f"{INDENT}[dim]Image:[/dim] {image_name} [dim](cached)[/dim]")

    dangling: int = count_dangling_images()
    if dangling > 0:
        console.print(f"{INDENT}[yellow]Warning:[/yellow] {dangling} dangling Docker image(s) using disk space")
        console.print(f"{INDENT}[dim]Clean up with: docker image prune -f[/dim]")

    # Forward all DLAB_* env vars from host to container
    extra_env: dict[str, str] = {key: value for key, value in os.environ.items() if key.startswith("DLAB_")}
    for key, value in extra_env.items():
        console.print(f"{INDENT}[dim]{key}={value}[/dim]")

    try:
        start_container(image_name, work_dir, container_name, env_file=args.env_file, extra_env=extra_env)
    except ValueError as e:
        console.print(f"{INDENT}[bold red]Error:[/bold red] {e}", highlight=False)
        return 1
    console.print(f"{INDENT}[green]Container started:[/green] {container_name}")

    exit_code: int = 1
    try:
        _start(work_dir)
        if hooks["pre-run"]:
            console.print(next_step("Pre-run hooks"))
            exit_code = run_hooks(container_name, hooks["pre-run"], "pre-run", console, INDENT)
            if exit_code != 0:
                return exit_code

        console.print(next_step("Running agent ..."))
        _monitor_hint(console, work_dir)
        exit_code, _, stderr = _run_with_log_spinner(
            console, INDENT, Path(work_dir) / LOGS_DIR,
            lambda: run_opencode(container_name, prompt, model, Path(work_dir) / LOGS_DIR),
        )
        if stderr:
            console.print(f"{INDENT}[red]{stderr}[/red]", highlight=False)

        if hooks["post-run"]:
            console.print(next_step("Post-run hooks"))
            run_hooks(container_name, hooks["post-run"], "post-run", console, INDENT)
        return exit_code
    finally:
        console.print(next_step("Cleanup"))
        # Fix file ownership before stopping (container runs as root)
        exec_command(container_name, ["chown", "-R", f"{os.getuid()}:{os.getgid()}", "/workspace", "/_opencode_logs"])
        console.print(f"{INDENT}[dim]Stopping container...[/dim]")
        stop_container(container_name)


def cmd_run(args: argparse.Namespace) -> int:
    """
    Handle run mode: create (or resume) a session and run the agent.

    Every input is validated before anything is created or changed; Docker is
    checked only after that. The session's ``.state.json`` records each status
    change (see ``dlab.session.TRANSITIONS``).

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success, 130 if interrupted, non-zero for failure).
    """
    if not args.dpack:
        return _fail("--dpack is required for run mode. Fix: pass --dpack <decision-pack directory>.")

    try:
        config: dict[str, Any] = load_dpack_config(args.dpack)
    except ValueError as e:
        return _fail(str(e))

    # Auto-default --env-file to decision-pack .env if present
    if not args.env_file:
        dpack_env: Path = Path(config["config_dir"]) / ".env"
        if dpack_env.is_file():
            args.env_file = str(dpack_env)
    env_file_missing: bool = not args.env_file
    no_sandboxing: bool = getattr(args, "no_sandboxing", False)
    continue_mode: bool = bool(args.continue_dir)

    try:
        prompt, model = _read_inputs(args, config)
        pf_errors, pf_warnings = preflight_check(model, config["config_dir"], args.env_file, no_sandboxing)
    except ValueError as e:
        return _fail(str(e))

    console: Console = _make_console()
    if pf_errors:
        for message in pf_errors:
            console.print(f"[red]Error:[/red] {message}")
        return 1
    for warn in pf_warnings:
        console.print(f"[yellow]Model fallback:[/yellow] {warn}")

    # Execution backend checks come after input validation.
    if no_sandboxing:
        if shutil.which("opencode") is None:
            console.print("[bold red]Error:[/bold red] opencode is not installed.")
            console.print("Install with: [bold]curl -fsSL https://opencode.ai/install | bash[/bold]")
            console.print("See: [dim]https://opencode.ai[/dim]")
            return 1
    elif not is_docker_available():
        err: Console = Console(stderr=True, highlight=False)
        err.print(
            "Oops, couldn't find a running Docker daemon. "
            "decision-lab attempts to use Docker for sandboxing "
            "and locked environments by default.\n"
        )
        err.print("To run locally without sandboxing, add the [cyan]--no-sandboxing[/cyan] flag to the command.\n")
        err.print(
            "[yellow]Warning: without sandboxing, decision-lab "
            "will potentially have access to your whole system. "
            "Please be aware of the risk.[/yellow]"
        )
        return 1

    if continue_mode:
        try:
            resumed: str | None = _prepare_resume(args, config, model)
        except (ValueError, OSError) as e:
            return _fail(str(e))
        if resumed is None:
            return 0
        work_dir: str = resumed
    else:
        try:
            state: dict[str, Any] = create_session(
                config, args.data, work_dir=args.work_dir, orchestrator_model=model,
                env_file=args.env_file, no_sandboxing=no_sandboxing,
            )
        except ValueError as e:
            err_msg: str = str(e)
            if "already exists" in err_msg:
                work_path_str: str = str(args.work_dir or "")
                console.print(
                    f"Oops, work directory [bold]{work_path_str}[/bold] already exists.\n"
                    f"Fix: choose another --work-dir, or remove it with: [cyan]rm -rf {work_path_str}[/cyan]",
                    soft_wrap=True,
                )
            else:
                print(f"Error: {e}", file=sys.stderr)
            return 1
        work_dir = state["work_dir"]

    # --- Header ---
    mode_note: str = " [dim]·[/dim] [yellow]no sandboxing[/yellow]" if no_sandboxing else ""
    console.print(f"[bold]dlab[/bold] [dim]·[/dim] {config['name']} [dim]·[/dim] {model}{mode_note}")
    console.print(f"[dim]Continuing:[/dim] {work_dir}" if continue_mode else f"[dim]Session:[/dim]    {work_dir}")
    if env_file_missing:
        console.print(f"{INDENT}[yellow]Warning:[/yellow] No --env-file provided and no .env found in decision-pack.")
        console.print(f"{INDENT}[yellow]         The agent may fail if it needs API keys.[/yellow]")
    console.print()

    step: int = 0
    total_steps: int = 3  # setup + agent + cleanup
    if not no_sandboxing:
        total_steps += bool(config["hooks"]["pre-run"]) + bool(config["hooks"]["post-run"])

    def next_step(label: str) -> str:
        nonlocal step
        step += 1
        return f"[bold]\\[{step}/{total_steps}] {label}[/bold]"

    exit_code: int = 1
    interrupted: bool = False
    try:
        with _signals_interrupt():
            runner = _run_local if no_sandboxing else _run_docker
            exit_code = runner(args, config, work_dir, prompt, model, console, next_step)
    except KeyboardInterrupt:
        interrupted = True
        exit_code = 130
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        console.print(f"{INDENT}[bold red]Error:[/bold red] {e}", highlight=False)
        exit_code = 1
    finally:
        _settle(work_dir, exit_code, interrupted)

    if no_sandboxing:
        console.print(next_step("Cleanup"))
    if interrupted:
        console.print(f"{INDENT}[yellow]Interrupted.[/yellow]")
    elif exit_code == 0:
        console.print(f"{INDENT}[bold green]Done.[/bold green]")
    else:
        console.print(f"{INDENT}[bold red]Done (exit code {exit_code}).[/bold red]")
    return exit_code
