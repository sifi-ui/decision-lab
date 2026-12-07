"""G5 end to end: run the real `dlab install`, then the wrapper it wrote, and check against TLC.

A fake ``dlab`` executable placed first on PATH records the argv the wrapper passes;
it is a real program, not a mock.
"""
import json
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from dlab import install
from golden import tlc

ROOT: Path = Path(__file__).resolve().parents[3]
SPEC: Path = ROOT / "golden" / "specs" / "install"
FAKE_DLAB: str = """#!{python}
import json, os, sys
with open(os.environ["FAKE_DLAB_RECORD"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
"""


@pytest.fixture(scope="module")
def spec_transitions() -> set[tuple[str, str]]:
    """The `step` edges TLC finds in Install.tla."""
    return tlc.transitions(SPEC / "Install.tla", SPEC / "Install.cfg", "step")


def seed_dpack(parent: Path, dirname: str = "my-pack", name: str = "my-pack", cli_name: str | None = None) -> Path:
    """Write a minimal valid decision-pack and return its directory."""
    pack: Path = parent / dirname
    (pack / "docker").mkdir(parents=True)
    (pack / "opencode").mkdir()
    config: dict[str, str] = {"name": name, "description": "e2e pack", "docker_image_name": "e2e-pack",
                              "default_model": "anthropic/claude-sonnet-4-0"}
    if cli_name is not None:
        config["cli_name"] = cli_name
    (pack / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return pack


def run_install(pack: Path, bin_dir: Path, path_env: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run `python -m dlab.cli install` exactly as a user would."""
    env: dict[str, str] = {**os.environ, "PYTHONPATH": str(ROOT)}
    if path_env is not None:
        env["PATH"] = path_env
    return subprocess.run([sys.executable, "-m", "dlab.cli", "install", str(pack), "--bin-dir", str(bin_dir)],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


def recorded_steps(stdout: str) -> list[str]:
    """The install steps cmd_install reports."""
    lines: list[str] = [ln for ln in stdout.splitlines() if ln.startswith("Install steps: ")]
    assert len(lines) == 1, stdout
    return lines[0].removeprefix("Install steps: ").split(" -> ")


def assert_conforms(steps: list[str], allowed: set[tuple[str, str]]) -> None:
    """Every consecutive pair of recorded steps is a TLC transition."""
    assert steps[0] == "rendered"
    for pair in zip(steps, steps[1:], strict=False):
        assert pair in allowed, f"{pair} is not a transition of Install.tla"


def fake_dlab(tmp_path: Path) -> tuple[Path, Path]:
    """Create a recording `dlab` executable; return (its directory, record file)."""
    fake_bin: Path = tmp_path / "fakebin"
    fake_bin.mkdir()
    exe: Path = fake_bin / "dlab"
    exe.write_text(FAKE_DLAB.format(python=sys.executable), encoding="utf-8")
    exe.chmod(0o755)
    return fake_bin, tmp_path / "dlab-calls.jsonl"


def run_wrapper(wrapper: Path, tmp_path: Path, *args: str) -> list[list[str]]:
    """Execute the installed wrapper with the fake dlab on PATH; return the recorded argv lists."""
    fake_bin, record = fake_dlab(tmp_path)
    env: dict[str, str] = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
                           "FAKE_DLAB_RECORD": str(record)}
    proc = subprocess.run([str(wrapper), *args], env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_fresh_install_then_reinstall(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    """absent -> installed, the wrapper runs dlab with --dpack, then owned -> installed."""
    pack: Path = seed_dpack(tmp_path)
    bin_dir: Path = tmp_path / "bin"
    slot: Path = bin_dir / "my-pack"
    assert install.classify_slot(slot) == "absent"

    first = run_install(pack, bin_dir)
    assert first.returncode == 0, first.stderr
    steps: list[str] = recorded_steps(first.stdout)
    assert steps == ["rendered", "absent", "installed"]
    assert_conforms(steps, spec_transitions)
    assert slot.read_text(encoding="utf-8") == install.render_wrapper("my-pack", str(pack.resolve()))
    assert slot.stat().st_mode & stat.S_IXUSR
    assert install.classify_slot(slot) == "owned"

    calls: list[list[str]] = run_wrapper(slot, tmp_path, "--help")
    assert calls == [["--dpack", str(pack.resolve()), "--help"]]

    second = run_install(pack, bin_dir)
    assert second.returncode == 0, second.stderr
    steps = recorded_steps(second.stdout)
    assert steps == ["rendered", "owned", "installed"]
    assert_conforms(steps, spec_transitions)
    assert install.classify_slot(slot) == "owned"
    assert [p.name for p in bin_dir.iterdir()] == ["my-pack"]


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
@pytest.mark.parametrize("kind", ["file", "symlink", "directory"])
def test_foreign_slot_is_refused_and_untouched(tmp_path: Path, kind: str,
                                               spec_transitions: set[tuple[str, str]]) -> None:
    """foreign -> refused: exit non-zero with Fix:, and the foreign entry is left exactly as it was."""
    pack: Path = seed_dpack(tmp_path)
    bin_dir: Path = tmp_path / "bin"
    bin_dir.mkdir()
    slot: Path = bin_dir / "my-pack"
    target: Path = tmp_path / "their-tool"
    target.write_bytes(b"#!/bin/sh\necho mine\n")
    if kind == "file":
        slot.write_bytes(target.read_bytes())
    elif kind == "symlink":
        slot.symlink_to(target)
    else:
        slot.mkdir()
    assert install.classify_slot(slot) == "foreign"

    result = run_install(pack, bin_dir)
    assert result.returncode != 0
    assert "Fix:" in result.stderr
    steps: list[str] = recorded_steps(result.stdout)
    assert steps == ["rendered", "foreign", "refused"]
    assert_conforms(steps, spec_transitions)
    if kind == "file":
        assert slot.read_bytes() == b"#!/bin/sh\necho mine\n"
    elif kind == "symlink":
        assert slot.is_symlink() and os.readlink(slot) == str(target)
    else:
        assert slot.is_dir() and not any(slot.iterdir())
    assert target.read_bytes() == b"#!/bin/sh\necho mine\n"
    assert [p.name for p in bin_dir.iterdir()] == ["my-pack"]


@pytest.mark.golden("G5")
@pytest.mark.parametrize("cli_name", ["../escape", "/etc/escape", "dlab", "a b", "x;rm -rf ~"])
def test_bad_cli_name_rejected(tmp_path: Path, cli_name: str) -> None:
    """Traversal, absolute paths, shell text and 'dlab' itself are rejected before any write."""
    pack: Path = seed_dpack(tmp_path, cli_name=cli_name)
    bin_dir: Path = tmp_path / "area" / "bin"
    result = run_install(pack, bin_dir)
    assert result.returncode != 0
    assert "Fix:" in result.stderr
    assert not (tmp_path / "area").exists()
    assert not (tmp_path / "area" / "escape").exists()


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_hostile_pack_path_reaches_dlab_literally(tmp_path: Path, spec_transitions: set[tuple[str, str]]) -> None:
    """A pack directory full of quotes and shell text is embedded as data, not code."""
    hostile: str = 'p"""\'$(touch pwned)`id`{x}\\'
    pack: Path = seed_dpack(tmp_path, dirname=hostile)
    bin_dir: Path = tmp_path / "bin"
    result = run_install(pack, bin_dir)
    assert result.returncode == 0, result.stderr
    assert_conforms(recorded_steps(result.stdout), spec_transitions)
    calls: list[list[str]] = run_wrapper(bin_dir / "my-pack", tmp_path, "--prompt", "hi")
    assert calls == [["--dpack", str(pack.resolve()), "--prompt", "hi"]]
    assert not (ROOT / "pwned").exists() and not (tmp_path / "pwned").exists()


@pytest.mark.golden("G5")
@pytest.mark.requires("java")
def test_concurrent_reinstalls_leave_one_whole_wrapper(tmp_path: Path,
                                                      spec_transitions: set[tuple[str, str]]) -> None:
    """Parallel installs of the same name all succeed and leave one complete wrapper, no temp files."""
    pack: Path = seed_dpack(tmp_path)
    bin_dir: Path = tmp_path / "bin"
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: run_install(pack, bin_dir), range(6)))
    for r in results:
        assert r.returncode == 0, r.stderr
        assert_conforms(recorded_steps(r.stdout), spec_transitions)
    assert [p.name for p in bin_dir.iterdir()] == ["my-pack"]
    assert (bin_dir / "my-pack").read_text(encoding="utf-8") == install.render_wrapper(
        "my-pack", str(pack.resolve()))


@pytest.mark.golden("G5")
def test_path_note_uses_exact_entries(tmp_path: Path) -> None:
    """A PATH entry that merely contains bin_dir as a substring does not count as on PATH."""
    pack: Path = seed_dpack(tmp_path)
    bin_dir: Path = tmp_path / "bin"
    near: str = os.pathsep.join([f"{bin_dir}2", os.environ["PATH"]])
    assert "may not be in your PATH" in run_install(pack, bin_dir, near).stdout
    exact: str = os.pathsep.join([str(bin_dir), os.environ["PATH"]])
    assert "may not be in your PATH" not in run_install(pack, bin_dir, exact).stdout
