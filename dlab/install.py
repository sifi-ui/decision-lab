"""`dlab install`: write a shortcut command for a decision-pack (golden path G5)."""

import argparse
import os
import stat
import sys
from pathlib import Path
from typing import Any


from dlab.config import load_dpack_config

# Note: Console must be created per-call (not module-level) so pytest capsys
# can capture output. Use _make_console() in command functions.


WRAPPER_TEMPLATE: str = '''#!/usr/bin/env python3
"""
Auto-generated wrapper for {dpack_name}.
Created by: dlab install
"""

import subprocess
import sys

CONFIG_DIR = "{config_dir}"


def main() -> None:
    cmd = ["dlab", "--dpack", CONFIG_DIR] + sys.argv[1:]
    result = subprocess.run(cmd)
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
'''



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
        print(f"Error: {e}", file=sys.stderr)
        return 1

    dpack_name: str = config["name"]
    cli_name: str = config.get("cli_name", "") or dpack_name
    config_dir: str = config["config_dir"]

    bin_dir: Path = Path(args.bin_dir)
    if not bin_dir.exists():
        bin_dir.mkdir(parents=True)

    wrapper_path: Path = bin_dir / cli_name
    wrapper_content: str = WRAPPER_TEMPLATE.format(
        dpack_name=dpack_name,
        config_dir=config_dir,
    )

    wrapper_path.write_text(wrapper_content)

    current_mode: int = wrapper_path.stat().st_mode
    wrapper_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    print(f"Installed wrapper: {wrapper_path}")
    print(f"decision-pack: {dpack_name}")
    if cli_name != dpack_name:
        print(f"CLI name: {cli_name}")
    print(f"Config: {config_dir}")

    if str(bin_dir) not in os.environ.get("PATH", ""):
        print()
        print(f"Note: {bin_dir} may not be in your PATH")
        print(f"Add to your shell config: export PATH=\"{bin_dir}:$PATH\"")

    return 0

