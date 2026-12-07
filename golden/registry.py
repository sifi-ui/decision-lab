"""The golden path registry: paths, owners, specs, tests, and the locks that tie them."""
import hashlib
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT: Path = Path(__file__).resolve().parent.parent
REGISTRY: Path = ROOT / "golden" / "registry.yaml"
DRIFT_LOCK: Path = ROOT / "golden" / "drift.lock.json"
GUARD_LOCK: Path = ROOT / "golden" / "guard.lock.json"
TEST_KINDS: tuple[str, ...] = ("e2e", "conformance", "fuzz", "unit")


def load() -> dict[str, Any]:
    """Load and structurally validate the registry."""
    reg: dict[str, Any] = yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))
    for key in ("core", "guard_files", "specs", "paths"):
        if key not in reg:
            raise ValueError(f"golden/registry.yaml is missing '{key}'. Fix: add the '{key}' section.")
    return reg


@lru_cache(maxsize=None)
def _glob_re(pattern: str) -> re.Pattern[str]:
    out: str = ""
    i: int = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(f"^{out}$")


def matches(path: str, patterns: list[str]) -> bool:
    """True when ``path`` (repo-relative, POSIX) matches any glob in ``patterns``."""
    return any(_glob_re(p).match(path) for p in patterns)


def tracked_files() -> list[str]:
    """Every file git tracks plus untracked, non-ignored files."""
    out: str = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout
    return sorted({f for f in out.splitlines() if (ROOT / f).is_file()})


def changed_files(base: str) -> list[str]:
    """Files changed between ``base`` and the working tree (committed, staged, unstaged, untracked)."""
    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return out.splitlines()
    merge_base: str = git("merge-base", base, "HEAD")[0]
    files: set[str] = set(git("diff", "--name-only", merge_base))
    files |= set(git("ls-files", "--others", "--exclude-standard"))
    return sorted(files)


def affected(files: list[str]) -> dict[str, Any]:
    """Map changed files to golden paths.

    Returns
    -------
    dict
        ``full`` (a core file changed), ``paths`` (sorted path ids), and
        ``by_file`` (file -> path ids or ["core"]).
    """
    reg: dict[str, Any] = load()
    by_file: dict[str, list[str]] = {}
    full: bool = False
    for f in files:
        hit: list[str] = []
        if matches(f, reg["core"]):
            full = True
            hit.append("core")
        for pid, p in reg["paths"].items():
            if matches(f, p["owners"]) or matches(f, path_test_files(p)):
                hit.append(pid)
        for sid, s in reg["specs"].items():
            if matches(f, spec_files(s)):
                hit += [pid for pid, p in reg["paths"].items() if sid in p.get("specs", [])]
        if hit:
            by_file[f] = sorted(set(hit))
    paths: set[str] = set(reg["paths"]) if full else {p for v in by_file.values() for p in v if p != "core"}
    return {"full": full, "paths": sorted(paths), "by_file": by_file}


def path_test_files(p: dict[str, Any]) -> list[str]:
    """All test files a golden path declares."""
    t: dict[str, Any] = p.get("tests", {})
    files: list[str] = []
    for kind in TEST_KINDS:
        v = t.get(kind, [])
        files += [v] if isinstance(v, str) else list(v)
    return files


def spec_files(s: dict[str, Any]) -> list[str]:
    """Every file that makes up a spec: module, config and broken variants."""
    files: list[str] = [s["module"], s["config"]]
    for b in s.get("broken", []):
        files.append(b["config"])
        if "module" in b:
            files.append(b["module"])
    return sorted(set(files))


def _digest(files: list[str]) -> str:
    h = hashlib.sha256()
    for f in sorted(set(files)):
        h.update(f.encode() + b"\0")
        p: Path = ROOT / f
        h.update(p.read_bytes() if p.exists() else b"<missing>")
        h.update(b"\0")
    return h.hexdigest()


def drift_state() -> dict[str, dict[str, str]]:
    """Current hashes of each spec and of the code it models."""
    return {sid: {"spec": _digest(spec_files(s)), "models": _digest(s["models"])}
            for sid, s in load()["specs"].items()}


def guard_state() -> dict[str, str]:
    """Current hash of every guard file."""
    globs: list[str] = load()["guard_files"]
    lock: str = GUARD_LOCK.relative_to(ROOT).as_posix()
    return {f: _digest([f]) for f in tracked_files() if matches(f, globs) and f != lock}


def read_lock(path: Path) -> dict[str, Any]:
    """Read a lock file, or an empty dict if it does not exist."""
    return json.loads(path.read_text()) if path.exists() else {}


def write_lock(path: Path, data: dict[str, Any]) -> None:
    """Write a lock file deterministically."""
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
