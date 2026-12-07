"""
Session management for dlab work directories.

A work directory's ``.state.json`` is a small state machine (golden paths G1, G2;
spec ``golden/specs/session/Session.tla``). ``advance()`` is the only way to change
its status: it refuses moves not in ``TRANSITIONS`` and appends every move to the
state's ``history`` list, written atomically.
"""

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from dlab import names
from dlab.fs_atomic import remove_owned, replace_dir, write_text
from dlab.model_fallback import process_opencode_dir
from dlab.parallel_tool import PARALLEL_AGENTS_SOURCE


STATE_FILE: str = ".state.json"
LOGS_DIR: str = "_opencode_logs"


class Status(str, Enum):
    """Status of a session work directory, as stored in ``.state.json``."""

    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


# The transition relation; must equal the one TLC derives from Session.tla.
TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    (Status.CREATED.value, Status.RUNNING.value),
    (Status.CREATED.value, Status.FAILED.value),
    (Status.CREATED.value, Status.INTERRUPTED.value),
    (Status.RUNNING.value, Status.COMPLETED.value),
    (Status.RUNNING.value, Status.FAILED.value),
    (Status.RUNNING.value, Status.INTERRUPTED.value),
    (Status.FAILED.value, Status.RUNNING.value),
    (Status.INTERRUPTED.value, Status.RUNNING.value),
})
# Statuses from which --continue-dir may start a new run.
RESUMABLE: frozenset[str] = frozenset({Status.CREATED.value, Status.FAILED.value, Status.INTERRUPTED.value})


def _session_dir_prefix(dpack_name: str) -> str:
    """Build session directory prefix from decision-pack name."""
    return f"dlab-{dpack_name}-workdir-"


def get_next_sequence_number(base_dir: str, dpack_name: str = "analysis") -> int:
    """
    Find the next available sequence number for session directories.

    Parameters
    ----------
    base_dir : str
        Directory to search for existing session directories.
    dpack_name : str
        decision-pack name used as directory prefix.

    Returns
    -------
    int
        Next available sequence number (starts at 1).
    """
    base_path: Path = Path(base_dir)
    if not base_path.exists():
        return 1

    prefix: str = _session_dir_prefix(dpack_name)
    pattern: re.Pattern[str] = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    max_seq: int = 0

    for item in base_path.iterdir():
        if item.is_dir():
            match: re.Match[str] | None = pattern.match(item.name)
            if match:
                seq: int = int(match.group(1))
                max_seq = max(max_seq, seq)

    return max_seq + 1


def copy_data_to_workdir(data_dir: str, work_dir: str) -> None:
    """
    Copy source data directory to the work directory.

    Parameters
    ----------
    data_dir : str
        Path to the source data directory.
    work_dir : str
        Path to the work directory.

    Raises
    ------
    ValueError
        If data_dir does not exist or is not a directory.
    """
    data_path: Path = Path(data_dir)
    if not data_path.exists():
        raise ValueError(f"Data directory does not exist: {data_dir}")
    if not data_path.is_dir():
        raise ValueError(f"Data path is not a directory: {data_dir}")

    dest_path: Path = Path(work_dir) / "data"
    shutil.copytree(data_path, dest_path)


def copy_data_paths_to_workdir(paths: list[str], work_dir: str) -> None:
    """
    Copy data files and/or directories into the work directory.

    Parameters
    ----------
    paths : list[str]
        Paths to files or directories.
    work_dir : str
        Path to the work directory.

    Raises
    ------
    ValueError
        If any path does not exist.
    """
    dest_path: Path = Path(work_dir) / "data"
    dest_path.mkdir(parents=True, exist_ok=True)

    for p in paths:
        src: Path = Path(p)
        if not src.exists():
            raise ValueError(f"Data path does not exist: {p}")
        if src.is_dir():
            shutil.copytree(src, dest_path / src.name)
        else:
            shutil.copy2(src, dest_path / src.name)


def copy_opencode_config(config_dir: str, work_dir: str) -> None:
    """
    Copy opencode configuration from decision-pack to work directory.

    Parameters
    ----------
    config_dir : str
        Path to the decision-pack config directory.
    work_dir : str
        Path to the work directory.

    Raises
    ------
    ValueError
        If opencode directory does not exist in config_dir.
    """
    opencode_src: Path = Path(config_dir) / "opencode"
    if not opencode_src.exists():
        raise ValueError(f"opencode directory not found in: {config_dir}")

    opencode_dest: Path = Path(work_dir) / ".opencode"
    replace_dir(opencode_dest, lambda tmp: _copy_tree_into(opencode_src, tmp))


def _copy_tree_into(src: Path, dest: Path) -> None:
    """Copy the contents of ``src`` into the existing directory ``dest``."""
    shutil.copytree(src, dest, dirs_exist_ok=True)


def copy_hook_scripts(config: dict[str, Any], work_dir: str) -> None:
    """
    Copy hook scripts from decision-pack to work directory.

    Copies pre-run and post-run scripts referenced in config hooks
    to a _hooks/ directory in the work dir, preserving execute permissions.
    An existing _hooks/ is replaced atomically (on resume the scripts are
    refreshed from the decision-pack).

    Parameters
    ----------
    config : dict[str, Any]
        decision-pack configuration (from load_dpack_config).
    work_dir : str
        Path to the work directory.
    """
    hooks: dict[str, Any] = config.get("hooks", {})
    config_dir: Path = Path(config["config_dir"])
    work_path: Path = Path(work_dir)

    all_scripts: list[str] = hooks.get("pre-run", []) + hooks.get("post-run", [])
    if not all_scripts:
        return

    sources: list[Path] = []
    for script_name in all_scripts:
        src: Path = config_dir / names.hook_script(script_name)
        if not src.is_file():
            raise ValueError(f"Hook script not found: {script_name}. "
                             f"Fix: add {script_name} to {config_dir} or remove it from hooks in config.yaml.")
        sources.append(src)

    def _fill(tmp: Path) -> None:
        for src in sources:
            shutil.copy2(src, tmp / src.name)

    replace_dir(work_path / "_hooks", _fill)


def setup_opencode_config(
    config_dir: str,
    work_dir: str,
    orchestrator_model: str | None = None,
    env_file: str | None = None,
    no_sandboxing: bool = False,
) -> list[str]:
    """
    Set up opencode configuration in work directory.

    Copies the opencode config from decision-pack, validates model names,
    applies provider fallback, generates parallel-agents.ts if needed,
    and sets up package.json dependencies.

    Parameters
    ----------
    config_dir : str
        Path to the decision-pack config directory.
    work_dir : str
        Path to the work directory.
    orchestrator_model : str | None
        The orchestrator's model. If provided, agent configs referencing
        providers without API keys in env_file will be replaced with this.
    env_file : str | None
        Path to .env file for checking available provider keys.
    no_sandboxing : bool
        If True, also check os.environ for API keys.

    Returns
    -------
    list[str]
        Messages from model validation and fallback (warnings, replacements).
    """
    copy_opencode_config(config_dir, work_dir)

    # Validate model names and apply provider fallback
    messages: list[str] = []
    opencode_dest: Path = Path(work_dir) / ".opencode"
    if orchestrator_model:
        messages = process_opencode_dir(
            str(opencode_dest), orchestrator_model, env_file, no_sandboxing,
        )

    # Generate parallel-agents.ts if decision-pack has parallel_agents/ configs
    parallel_configs_dir: Path = opencode_dest / "parallel_agents"
    if parallel_configs_dir.exists() and any(parallel_configs_dir.glob("*.yaml")):
        tools_dir: Path = opencode_dest / "tools"
        tools_dir.mkdir(exist_ok=True)
        (tools_dir / "parallel-agents.ts").write_text(PARALLEL_AGENTS_SOURCE)

        # Ensure yaml dependency exists in package.json (needed by parallel-agents.ts)
        package_json_path: Path = opencode_dest / "package.json"
        if package_json_path.exists():
            pkg: dict[str, Any] = json.loads(package_json_path.read_text())
            if "dependencies" not in pkg:
                pkg["dependencies"] = {}
            if "yaml" not in pkg["dependencies"]:
                pkg["dependencies"]["yaml"] = "^2.0.0"
                package_json_path.write_text(json.dumps(pkg, indent=2))
        else:
            pkg = {"dependencies": {"yaml": "^2.0.0"}}
            package_json_path.write_text(json.dumps(pkg, indent=2))

    return messages


def _now() -> str:
    """Current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_state(work_dir: str | Path, state: dict[str, Any]) -> None:
    """
    Save session state to .state.json in work directory, atomically.

    Parameters
    ----------
    work_dir : str | Path
        Path to the work directory.
    state : dict[str, Any]
        Session state to persist.
    """
    write_text(Path(work_dir) / STATE_FILE, json.dumps(state, indent=2) + "\n")


def load_state(work_dir: str | Path) -> dict[str, Any]:
    """
    Load and check session state from a work directory.

    A state file written before ``history`` existed gets a one-entry history
    holding its current status.

    Parameters
    ----------
    work_dir : str | Path
        Path to the work directory.

    Returns
    -------
    dict[str, Any]
        Session state with ``status`` and ``history``.

    Raises
    ------
    ValueError
        If .state.json is missing, not JSON, or has an unknown status.
    """
    state_path: Path = Path(work_dir) / STATE_FILE
    if not state_path.is_file():
        raise ValueError(f"No {STATE_FILE} found in: {work_dir}. "
                         f"Fix: pass a work directory created by dlab.")
    try:
        state: Any = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"Invalid JSON in {state_path}: {e}. "
                         f"Fix: restore the file or start a new session.") from e
    if not isinstance(state, dict):
        raise ValueError(f"{state_path} does not hold a JSON object. "
                         f"Fix: restore the file or start a new session.")
    status: Any = state.get("status")
    if status not in {s.value for s in Status}:
        raise ValueError(f"{state_path} has unknown status {status!r}. "
                         f"Fix: restore the file or start a new session.")
    history: Any = state.get("history")
    if not isinstance(history, list) or not history:
        state["history"] = [{"status": status}]
    return state


def advance(work_dir: str | Path, new_status: str, fields: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Move a session to ``new_status``, recording the move in ``history``.

    Parameters
    ----------
    work_dir : str | Path
        Path to the work directory.
    new_status : str
        Target status (a ``Status`` value).
    fields : dict[str, Any] | None
        Extra state fields to set with this move (e.g. ``pid``, ``exit_code``).

    Returns
    -------
    dict[str, Any]
        The new state, as written.

    Raises
    ------
    ValueError
        If the move is not in ``TRANSITIONS``.
    """
    state: dict[str, Any] = load_state(work_dir)
    old: str = state["status"]
    new: str = Status(new_status).value
    if (old, new) not in TRANSITIONS:
        allowed: list[str] = sorted(b for a, b in TRANSITIONS if a == old)
        raise ValueError(f"Session in {work_dir} cannot move from {old!r} to {new!r} "
                         f"(allowed: {allowed or 'none, it is final'}). "
                         f"Fix: start a new session instead of reusing this directory.")
    state.update(fields or {})
    state["status"] = new
    state["history"].append({"status": new, "at": _now()})
    save_state(work_dir, state)
    return state


def _pid_alive(pid: Any) -> bool:
    """True if ``pid`` is a running process other than this one."""
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def validate_resume(continue_dir: str, dpack_name: str) -> dict[str, Any]:
    """
    Check that a work directory can be resumed, without changing anything.

    Parameters
    ----------
    continue_dir : str
        The --continue-dir argument.
    dpack_name : str
        Name of the decision-pack being run.

    Returns
    -------
    dict[str, Any]
        The session state (see ``load_state``).

    Raises
    ------
    ValueError
        If the directory is missing, not a dlab session, belongs to another
        decision-pack, is completed, or is in use by a live process.
    """
    if "\x00" in continue_dir:
        raise ValueError("Continue directory contains a NUL byte. Fix: pass a real directory path.")
    path: Path = Path(continue_dir)
    if not path.is_dir():
        raise ValueError(f"Continue directory not found: {continue_dir}. "
                         f"Fix: pass an existing dlab work directory.")
    if not (path / LOGS_DIR).is_dir():
        raise ValueError(f"{continue_dir} is not a dlab work directory (no {LOGS_DIR}/). "
                         f"Fix: pass a work directory created by dlab.")
    state: dict[str, Any] = load_state(path)
    owner: Any = state.get("dpack_name")
    if owner != dpack_name:
        raise ValueError(f"{continue_dir} belongs to decision-pack {owner!r}, not {dpack_name!r}. "
                         f"Fix: resume it with --dpack pointing at {owner!r}.")
    status: str = state["status"]
    if status == Status.COMPLETED.value:
        raise ValueError(f"Session in {continue_dir} is already completed. "
                         f"Fix: start a new session with --data (and --work-dir to pick its location).")
    if status == Status.RUNNING.value and _pid_alive(state.get("pid")):
        raise ValueError(f"Session in {continue_dir} is still running (pid {state['pid']}). "
                         f"Fix: wait for it to finish or stop that process, then resume.")
    return state


def recover_if_crashed(work_dir: str | Path) -> dict[str, Any]:
    """
    Mark a session left ``running`` by a dead process as ``interrupted``.

    Parameters
    ----------
    work_dir : str | Path
        Path to the work directory (already checked by ``validate_resume``).

    Returns
    -------
    dict[str, Any]
        The current state.
    """
    state: dict[str, Any] = load_state(work_dir)
    if state["status"] == Status.RUNNING.value and not _pid_alive(state.get("pid")):
        state = advance(work_dir, Status.INTERRUPTED.value, {"recovered": True})
    return state


def create_session(
    config: dict[str, Any],
    data_dir: str | list[str] | None,
    work_dir: str | None = None,
    base_dir: str | None = None,
    orchestrator_model: str | None = None,
    env_file: str | None = None,
    no_sandboxing: bool = False,
) -> dict[str, Any]:
    """
    Create a new session with work directory.

    Parameters
    ----------
    config : dict[str, Any]
        decision-pack configuration (from load_dpack_config).
    data_dir : str | list[str] | None
        Path to data directory, list of file/dir paths, or None.
    work_dir : str | None
        Explicit work directory path. If None, auto-generates one.
    base_dir : str | None
        Base directory for auto-generated work dirs. Defaults to current directory.
    orchestrator_model : str | None
        The orchestrator's model for provider fallback.
    env_file : str | None
        Path to .env file for checking available provider keys.
    no_sandboxing : bool
        If True, also check os.environ for API keys.

    Returns
    -------
    dict[str, Any]
        Session state including work_dir, config_dir, dpack_name, data_dir,
        status, and model_fallback_messages.

    Raises
    ------
    ValueError
        If data_dir is invalid or work_dir already exists.
    """
    if base_dir is None:
        base_dir = "."

    if work_dir is None:
        dpack_name: str = names.dpack_name(config.get("name", "analysis"))
        prefix: str = _session_dir_prefix(dpack_name)
        seq: int = get_next_sequence_number(base_dir, dpack_name)
        work_dir = str(Path(base_dir) / f"{prefix}{seq:03d}")

    work_path: Path = Path(work_dir).resolve()
    if work_path.exists():
        raise ValueError(f"Work directory already exists: {work_dir}")

    work_path.mkdir(parents=True)
    try:
        (work_path / LOGS_DIR).mkdir()

        # Initialize git repo so OpenCode treats this as a project root.
        # This prevents config traversal to parent directories.
        if not (work_path / ".git").exists():
            subprocess.run(
                ["git", "init"],
                cwd=work_path,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        if data_dir is not None:
            if isinstance(data_dir, list):
                # Multiple paths or single file — check if it's a single directory
                if len(data_dir) == 1 and Path(data_dir[0]).is_dir():
                    copy_data_to_workdir(data_dir[0], str(work_path))
                else:
                    copy_data_paths_to_workdir(data_dir, str(work_path))
            else:
                copy_data_to_workdir(data_dir, str(work_path))

        fallback_messages: list[str] = setup_opencode_config(
            config["config_dir"], str(work_path), orchestrator_model, env_file,
            no_sandboxing,
        )
        copy_hook_scripts(config, str(work_path))
    except BaseException:
        # Clean up the work dir we just created so the user can retry
        # without hitting "already exists"
        remove_owned(work_path, work_path.parent)
        raise

    data_dir_str: str = ""
    if data_dir is not None:
        if isinstance(data_dir, list):
            data_dir_str = ", ".join(str(Path(p).resolve()) for p in data_dir)
        else:
            data_dir_str = str(Path(data_dir).resolve())

    state: dict[str, Any] = {
        "work_dir": str(work_path),
        "config_dir": config["config_dir"],
        "dpack_name": config["name"],
        "data_dir": data_dir_str,
        "status": Status.CREATED.value,
        "history": [{"status": Status.CREATED.value, "at": _now()}],
        "model_fallback_messages": fallback_messages,
    }

    save_state(str(work_path), state)

    return state
