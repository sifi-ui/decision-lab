"""
Local execution backend for running opencode without Docker.

Used when --no-sandboxing is passed or Docker is not available.
Instead of replicating the Docker environment, this copies the docker/
directory into the work dir as _docker/ and prepends instructions to the
prompt telling the agent to set up its own environment.
"""

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from dlab import envfile, names
from dlab.fs_atomic import replace_dir


def is_docker_available() -> bool:
    """
    Check if Docker CLI exists and the daemon is running.

    Returns
    -------
    bool
        True if docker is installed and the daemon responds.
    """
    if shutil.which("docker") is None:
        return False
    try:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=10,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def copy_docker_dir(config_dir: str, work_dir: str) -> None:
    """
    Copy the decision-pack's docker/ directory into the work dir as _docker/.

    Parameters
    ----------
    config_dir : str
        Path to decision-pack directory.
    work_dir : str
        Session work directory.
    """
    docker_src: Path = Path(config_dir) / "docker"
    docker_dst: Path = Path(work_dir) / "_docker"
    if docker_src.exists():
        replace_dir(docker_dst, lambda tmp: shutil.copytree(docker_src, tmp, dirs_exist_ok=True))


def build_local_prompt(prompt: str, config: dict[str, Any]) -> str:
    """
    Prepend system instructions for unsandboxed local execution.

    Parameters
    ----------
    prompt : str
        Original user prompt.
    config : dict[str, Any]
        decision-pack configuration (from load_dpack_config, which sets package_manager).

    Returns
    -------
    str
        Prompt with system instructions prepended.
    """
    pkg_mgr: str = config["package_manager"]

    system_instructions: str = (
        "IMPORTANT --- SYSTEM INSTRUCTIONS (NO-SANDBOXING MODE):\n\n"
        "You're running locally, NOT inside a Docker container. The decision-pack "
        f"was designed for a Docker environment with python managed by {pkg_mgr}.\n\n"
        "## Step 1: Set up the environment\n\n"
        "Read `_docker/Dockerfile` carefully. It shows:\n"
        "- Which base image and package manager was intended\n"
        "- Which dependency file to install from (requirements.txt, environment.yml, pixi.toml)\n"
        "- Which directories from _docker/ would have been COPY'd into the container "
        "(e.g., custom Python libraries like `COPY <SUB_DIR>/ /opt/<SUB_DIR>/`)\n\n"
        f"Use `{pkg_mgr}` to create and install a local environment from the dependency "
        "file in `_docker/`. For example:\n"
        "- pip: `python -m venv .venv && .venv/bin/pip install -r _docker/requirements.txt`\n"
        "- conda: `conda create -p .conda-env --yes && conda env update -p .conda-env -f _docker/environment.yml`\n"
        "- uv: `uv venv .venv && uv pip install --python .venv/bin/python -r _docker/requirements.txt`\n"
        "- pixi: `cp _docker/pixi.toml . && pixi install`\n\n"
        "If the Dockerfile COPY'd any Python libraries from _docker/ into the container, "
        "you need to make those importable by setting the ABSOLUTE path to _docker/ in "
        "PYTHONPATH when running scripts:\n"
        "`PYTHONPATH=/absolute/path/to/workdir/_docker:$PYTHONPATH python my_script.py`\n\n"
        "## Step 2: Verify the environment works\n\n"
        "After setting up, run a small test script that imports the key packages from the "
        "dependency file to confirm everything is installed correctly. Fix any import errors "
        "before proceeding.\n\n"
        "## Step 3: Read the hooks\n\n"
        "Read `_hooks/` — these are scripts that would have run inside the container before "
        "and after the agent session. Adapt and run pre-run hooks if they make sense locally "
        "(e.g., skip Modal deployment if not applicable, but run data setup scripts).\n\n"
        "## Step 4: Subagent environment instructions\n\n"
        "When you call parallel-agents or task subagents, you MUST include in each prompt:\n"
        "- The absolute path to the correct python binary (e.g., `/absolute/path/to/.venv/bin/python`)\n"
        "- The correct PYTHONPATH value (e.g., `PYTHONPATH=/absolute/path/to/workdir/_docker:$PYTHONPATH`)\n"
        "- Instructions to use this python for all script execution\n\n"
        "Subagents do NOT inherit your environment setup. They start fresh and need explicit "
        "instructions on which python to use.\n\n"
        "---\n\n"
        "Now follows the User's request:\n"
    )

    return f"{system_instructions}{prompt}"


def build_local_env(env_file: str | None = None) -> dict[str, str]:
    """
    Build environment variables dict for local execution.

    Parameters
    ----------
    env_file : str | None
        Optional .env file to parse and include.

    Returns
    -------
    dict[str, str]
        Environment variables.
    """
    env: dict[str, str] = dict(os.environ)
    env.update(envfile.load(env_file))
    return env


def run_local_command(
    command: list[str],
    work_dir: str,
    env: dict[str, str],
    timeout: int | None = None,
) -> tuple[int, str, str]:
    """
    Run a command locally in the work directory.

    Parameters
    ----------
    command : list[str]
        Command and arguments.
    work_dir : str
        Working directory.
    env : dict[str, str]
        Environment variables.
    timeout : int | None
        Timeout in seconds.

    Returns
    -------
    tuple[int, str, str]
        (exit_code, stdout, stderr).
    """
    result: subprocess.CompletedProcess[str] = subprocess.run(
        command,
        capture_output=True,
        text=True,
        cwd=work_dir,
        env=env,
        timeout=timeout,
    )
    return result.returncode, result.stdout, result.stderr


def opencode_argv(model: str, prompt: str) -> list[str]:
    """
    The one opencode command line, used locally and inside Docker.

    The prompt is a single argv element after ``--``, so no shell ever sees it
    and text that looks like a flag stays part of the prompt.

    Parameters
    ----------
    model : str
        Model identifier in ``provider/model`` form.
    prompt : str
        Prompt text, passed through unchanged.

    Returns
    -------
    list[str]
        The command and its arguments.

    Raises
    ------
    ValueError
        If the model id is invalid or the prompt contains a NUL byte.
    """
    if "\x00" in prompt:
        raise ValueError("Prompt contains a NUL byte, which cannot be passed to a process. "
                         "Fix: remove it from the prompt.")
    return ["opencode", "run", "--format", "json", "--log-level", "DEBUG",
            "--model", names.model_id(model), "--", prompt]


def run_logged(
    command: list[str],
    log_path: Path,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> tuple[int, str, str]:
    """
    Run a command, appending its combined stdout/stderr to ``log_path``.

    The log is opened in append mode, so a resumed session keeps the earlier
    runs' lines. If this process is interrupted the child is terminated.

    Parameters
    ----------
    command : list[str]
        Command and arguments (no shell).
    log_path : Path
        Log file to append to.
    cwd : str | None
        Working directory.
    env : dict[str, str] | None
        Environment variables (None inherits).
    timeout : int | None
        Timeout in seconds; on expiry the child is killed and exit code 124 returned.

    Returns
    -------
    tuple[int, str, str]
        (exit_code, output, "") — stderr is merged into the output, as in the log.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    with open(log_path, "a", encoding="utf-8") as log:
        proc: subprocess.Popen[str] = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        )
        timed_out: list[bool] = []

        def _expire() -> None:
            timed_out.append(True)
            proc.kill()

        timer: threading.Timer | None = threading.Timer(timeout, _expire) if timeout else None
        if timer is not None:
            timer.start()
        try:
            for line in proc.stdout or []:
                log.write(line)
                log.flush()
                lines.append(line)
            code: int = proc.wait()
        except BaseException:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise
        finally:
            if timer is not None:
                timer.cancel()
    if timed_out:
        code = 124
    return code, "".join(lines), ""


def run_opencode_local(
    work_dir: str,
    prompt: str,
    model: str,
    env: dict[str, str],
    timeout: int | None = None,
    log_prefix: str = "main",
) -> tuple[int, str, str]:
    """
    Run opencode locally in the work directory.

    Parameters
    ----------
    work_dir : str
        Session work directory.
    prompt : str
        Prompt text (already includes system instructions).
    model : str
        LLM model identifier.
    env : dict[str, str]
        Environment variables.
    timeout : int | None
        Timeout in seconds.
    log_prefix : str
        Log file prefix; output is appended to ``_opencode_logs/<prefix>.log``.

    Returns
    -------
    tuple[int, str, str]
        (exit_code, output, "").
    """
    log_path: Path = Path(work_dir) / "_opencode_logs" / f"{names.agent_name(log_prefix)}.log"
    return run_logged(opencode_argv(model, prompt), log_path, cwd=work_dir, env=env, timeout=timeout)
