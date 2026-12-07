"""`dlab install`: write a shortcut command for a decision-pack (golden path G5).

The command lives in one slot, ``<bin_dir>/<cli_name>``. An install moves through
``TRANSITIONS`` (modeled in ``golden/specs/install/Install.tla``):

    rendered -> absent | owned | foreign -> installed | refused

``rendered`` means the config was validated, the names checked and the wrapper text
rendered. The slot is then classified: ``absent`` (nothing there), ``owned`` (a wrapper
``dlab install`` wrote, recognised by ``MARKER`` on its second line) or ``foreign``
(anything else: another program's file, a symlink, a directory). Absent and owned
slots are written atomically with ``fs_atomic.write_text``; a foreign slot is refused
and left untouched.

The wrapper runs ``dlab`` from ``PATH`` (``WRAPPER_RUNS``), as it always has: the
shortcut follows whichever dlab the user has installed, and the wrapper itself needs
only the standard library.
"""

import argparse
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from dlab import names
from dlab.config import load_dpack_config
from dlab.fs_atomic import write_text

WRAPPER_RUNS: str = "dlab"
WRAPPER_VERSION: str = "v1"
MARKER: str = f"# dlab-install-wrapper {WRAPPER_VERSION} for "
MARKER_RE: re.Pattern[str] = re.compile(
    r"# dlab-install-wrapper v1 for ([A-Za-z0-9][A-Za-z0-9_-]{0,63})")
# Bytes read from an existing slot to look for the marker.
MARKER_PROBE_BYTES: int = 4096

# The install state machine, equal to the `step` edges TLC finds in Install.tla.
TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    ("rendered", "absent"),
    ("rendered", "owned"),
    ("rendered", "foreign"),
    ("absent", "installed"),
    ("owned", "installed"),
    ("foreign", "refused"),
})

# Placeholders: {dpack_name} is a validated identifier (dlab.names.dpack_name);
# every other value is a Python literal produced by repr().
WRAPPER_TEMPLATE: str = '''#!/usr/bin/env python3
''' + MARKER + '''{dpack_name}
"""Shortcut for a dlab decision-pack. Written by `dlab install`; re-run it to update."""

import subprocess
import sys

DPACK_NAME = {dpack_literal}
CONFIG_DIR = {config_dir_literal}
DLAB = {dlab_literal}


def main() -> None:
    cmd = [DLAB, "--dpack", CONFIG_DIR, *sys.argv[1:]]
    try:
        result = subprocess.run(cmd)
    except FileNotFoundError:
        sys.exit(f"{{DLAB}} not found on PATH. Fix: install dlab or add it to PATH.")
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
'''


def render_wrapper(dpack_name: str, config_dir: str) -> str:
    """
    Render the wrapper script for a decision-pack.

    Parameters
    ----------
    dpack_name : str
        decision-pack name; must pass ``dlab.names.dpack_name``.
    config_dir : str
        Absolute path of the decision-pack directory, embedded literally.

    Returns
    -------
    str
        Python source of the wrapper.

    Raises
    ------
    ValueError
        If the name is invalid or ``config_dir`` is not an absolute path.
    """
    names.dpack_name(dpack_name)
    if not isinstance(config_dir, str) or "\x00" in config_dir or not os.path.isabs(config_dir):
        raise ValueError(f"Invalid decision-pack directory {config_dir!r}: it must be an absolute path "
                         f"without NUL bytes. Fix: pass the decision-pack directory as a real path.")
    return WRAPPER_TEMPLATE.format(
        dpack_name=dpack_name,
        dpack_literal=repr(dpack_name),
        config_dir_literal=repr(config_dir),
        dlab_literal=repr(WRAPPER_RUNS),
    )


def classify_slot(path: Path) -> str:
    """
    Classify the bin-dir slot a wrapper would be written to.

    Parameters
    ----------
    path : Path
        ``<bin_dir>/<cli_name>``.

    Returns
    -------
    str
        ``"absent"``, ``"owned"`` (a regular file whose second line is the dlab marker)
        or ``"foreign"`` (anything else).
    """
    if path.is_symlink():
        return "foreign"
    if not path.exists():
        return "absent"
    return "owned" if wrapper_owner(path) is not None else "foreign"


def wrapper_owner(path: Path) -> str | None:
    """
    Return the decision-pack name in a dlab wrapper's marker, or None if ``path`` is not one.

    Parameters
    ----------
    path : Path
        File to inspect.

    Returns
    -------
    str | None
        The decision-pack name recorded in the marker line.
    """
    if path.is_symlink() or not path.is_file():
        return None
    with open(path, "rb") as fh:
        head: bytes = fh.read(MARKER_PROBE_BYTES)
    lines: list[bytes] = head.split(b"\n")
    if len(lines) < 3:
        return None
    match: re.Match[str] | None = MARKER_RE.fullmatch(lines[1].decode("ascii", errors="replace"))
    return match.group(1) if match else None


def next_step(step: str) -> str:
    """
    Return the only step ``TRANSITIONS`` allows after ``step``.

    Parameters
    ----------
    step : str
        Current step (a slot classification).

    Returns
    -------
    str
        ``"installed"`` or ``"refused"``.

    Raises
    ------
    ValueError
        If ``TRANSITIONS`` has no single successor for ``step``.
    """
    targets: list[str] = sorted(b for a, b in TRANSITIONS if a == step)
    if len(targets) != 1:
        raise ValueError(f"Install step {step!r} has successors {targets}, expected exactly one. "
                         f"Fix: keep dlab.install.TRANSITIONS in step with golden/specs/install/Install.tla.")
    return targets[0]


def advance(history: list[str], step: str) -> None:
    """
    Append ``step`` to ``history`` if ``TRANSITIONS`` allows it.

    Parameters
    ----------
    history : list[str]
        Steps taken so far; the last one is the current step.
    step : str
        The next step.

    Raises
    ------
    ValueError
        If the move is not in ``TRANSITIONS``.
    """
    if (history[-1], step) not in TRANSITIONS:
        raise ValueError(f"Illegal install step {history[-1]} -> {step}. "
                         f"Fix: keep dlab.install in step with golden/specs/install/Install.tla.")
    history.append(step)


def install(config: dict[str, Any], bin_dir: Path) -> tuple[Path, list[str]]:
    """
    Write the wrapper for a loaded decision-pack config into ``bin_dir``.

    Parameters
    ----------
    config : dict[str, Any]
        Output of ``load_dpack_config``.
    bin_dir : Path
        Directory to install into; created if missing.

    Returns
    -------
    tuple[Path, list[str]]
        The slot path and the steps taken, e.g. ``["rendered", "owned", "installed"]``.

    Raises
    ------
    ValueError
        If a name is invalid.
    OSError
        If the bin directory cannot be read or written.
    """
    dpack_name: str = names.dpack_name(config["name"])
    cli_name: str = names.cli_name(config.get("cli_name") or dpack_name)
    content: str = render_wrapper(dpack_name, config["config_dir"])
    history: list[str] = ["rendered"]

    slot: Path = bin_dir / cli_name
    advance(history, classify_slot(slot))
    outcome: str = next_step(history[-1])
    if outcome == "installed":
        write_text(slot, content, mode=0o755)
    advance(history, outcome)
    return slot, history


def on_path(bin_dir: Path, path_env: str) -> bool:
    """
    Return True if ``bin_dir`` is one of the entries of a ``PATH`` string.

    Parameters
    ----------
    bin_dir : Path
        Directory to look for.
    path_env : str
        Value of ``PATH``.

    Returns
    -------
    bool
        True when an entry names the same directory (exact entries, not substrings).
    """
    target: Path = bin_dir.expanduser().resolve()
    return any(Path(entry).expanduser().resolve() == target
               for entry in path_env.split(os.pathsep) if entry)


def _fail(message: str, fix: str) -> int:
    print(f"Error: {message}", file=sys.stderr)
    if "Fix:" not in message:
        print(f"Fix: {fix}", file=sys.stderr)
    return 1


def cmd_install(args: argparse.Namespace) -> int:
    """
    Handle install mode - create wrapper script for a decision-pack.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.

    Returns
    -------
    int
        Exit code (0 for success, non-zero for failure).
    """
    try:
        config: dict[str, Any] = load_dpack_config(args.dpack_path)
    except ValueError as e:
        return _fail(str(e), "point dlab install at a decision-pack directory with docker/, "
                             "opencode/ and a valid config.yaml.")

    bin_dir: Path = Path(args.bin_dir).expanduser()
    try:
        slot, history = install(config, bin_dir)
    except ValueError as e:
        return _fail(str(e), "fix the decision-pack's config.yaml.")
    except OSError as e:
        return _fail(f"could not install into {bin_dir}: {e}",
                     "pass a writable directory with --bin-dir.")

    print(f"Install steps: {' -> '.join(history)}")
    if history[-1] == "refused":
        return _fail(f"{slot} already exists and was not written by dlab install; it was left untouched.",
                     f"remove or rename {slot}, or set a different cli_name in "
                     f"{Path(config['config_dir']) / 'config.yaml'}.")

    print(f"Installed wrapper: {slot}")
    print(f"decision-pack: {config['name']}")
    if slot.name != config["name"]:
        print(f"CLI name: {slot.name}")
    print(f"Config: {config['config_dir']}")

    if not on_path(bin_dir, os.environ.get("PATH", "")):
        print()
        print(f"Note: {bin_dir} may not be in your PATH")
        print(f"Add to your shell config: export PATH={shlex.quote(str(bin_dir))}:\"$PATH\"")

    return 0
