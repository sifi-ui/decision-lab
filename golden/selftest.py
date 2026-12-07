"""Prove the gate bites: plant known regressions in a throwaway worktree and require CI to catch each.

Each sabotage in ``golden/sabotage.yaml`` is a one-line edit that breaks a golden path the way a
plausible bad change would. For each one this runs ``python -m golden ci --base HEAD`` on a clean
copy of HEAD with the edit applied and requires it to fail. A control edit that touches no golden
path must pass, and fast. This is the executable form of the stop condition: a change that breaks
a golden path fails CI by itself, and a change that touches none of them stays fast.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from golden.registry import ROOT

SABOTAGE: Path = ROOT / "golden" / "sabotage.yaml"


def _git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _apply(tree: Path, edit: dict[str, Any]) -> None:
    path: Path = tree / edit["file"]
    text: str = path.read_text(encoding="utf-8") if path.exists() else ""
    if "append" in edit:
        path.write_text(text + edit["append"], encoding="utf-8")
        return
    count: int = text.count(edit["find"])
    if count != 1:
        raise ValueError(f"sabotage {edit['name']!r}: expected the find text exactly once in {edit['file']}, "
                         f"found {count}. Fix: update golden/sabotage.yaml to match the current code.")
    path.write_text(text.replace(edit["find"], edit["replace"]), encoding="utf-8")


def _golden(tree: Path, *args: str) -> tuple[int, float, str]:
    env: dict[str, str] = {k: v for k, v in os.environ.items() if k not in ("GOLDEN_STRICT", "GOLDEN_BASE")}
    start: float = time.monotonic()
    proc = subprocess.run([sys.executable, "-m", "golden", *args], cwd=tree, env=env,
                          capture_output=True, text=True)
    return proc.returncode, time.monotonic() - start, proc.stdout + proc.stderr


def _caught_by(output: str) -> str:
    """Name the first check that failed, in the order ``golden ci`` runs them."""
    for marker, stage in (("[lint-disable-comment]", "guard: disable comment"),
                          ("[skipped-test]", "guard: skipped test"), ("[bypass-flag]", "guard: bypass flag"),
                          ("[guard-edited]", "guard lock"), ("code it models changed", "drift lock"),
                          ("broken variant", "TLC broken twin"), ("TLC found an error", "TLC"),
                          ("FAIL ", "registry"), ("ERROR collecting", "tests (collection)"),
                          (" failed", "tests"), (" error", "tests")):
        if marker in output:
            return stage
    return "?"


def run(names: list[str] | None = None, report: Path | None = None) -> int:
    """Run every sabotage (or the named ones) and the control; return 0 if the gate behaved.

    ``report`` optionally receives the results as JSON.
    """
    if _git("status", "--porcelain", "--untracked-files=no").strip():
        print("selftest runs against HEAD; commit your changes first. Fix: git commit, then rerun.")
        return 2
    plan: dict[str, Any] = yaml.safe_load(SABOTAGE.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = [c for c in plan["sabotage"] if not names or c["name"] in names]
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="golden-selftest-") as tmp:
        tree: Path = Path(tmp) / "tree"
        _git("worktree", "add", "--detach", str(tree), "HEAD")
        try:
            for case in [*cases, {**plan["control"], "control": True}]:
                _git("checkout", "--", ".", cwd=tree)
                _git("clean", "-fdq", cwd=tree)
                _apply(tree, case)
                code, secs, out = _golden(tree, "ci", "--base", "HEAD")
                control: bool = case.get("control", False)
                if control:
                    ok: bool = code == 0 and secs <= plan["control"]["max_seconds"]
                    caught: str = "-"
                elif case.get("gate_only"):
                    ok = code != 0
                    caught = f"gate:{_caught_by(out)}"
                else:
                    # The gate must fail, and the behavioural proofs alone (spec + tests, with the drift
                    # and guard locks out of the picture) must fail too: re-locking cannot hide a bug.
                    proof_code, proof_secs, proof_out = _golden(tree, "prove", "--base", "HEAD")
                    ok = code != 0 and proof_code != 0
                    caught = f"gate:{_caught_by(out)} proofs:{_caught_by(proof_out) if proof_code else 'MISSED'}"
                    secs += proof_secs
                    out += proof_out
                results.append({"name": case["name"], "path": case.get("path", "-"), "expect":
                                "pass fast" if control else "fail", "exit": code, "seconds": round(secs, 1),
                                "caught_by": caught, "ok": ok})
                mark: str = "ok " if ok else "BAD"
                print(f"[{mark}] {case['name']:<40} exit={code} {secs:6.1f}s {results[-1]['caught_by']}",
                      flush=True)
                if not ok:
                    print(out[-3000:])
        finally:
            _git("worktree", "remove", "--force", str(tree))
    if report is not None:
        report.write_text(json.dumps(results, indent=2) + "\n")
    bad: list[str] = [r["name"] for r in results if not r["ok"]]
    print(f"[selftest] {len(results) - len(bad)}/{len(results)} behaved"
          + (f"; NOT CAUGHT or too slow: {bad}. Fix: strengthen the proofs for those paths." if bad else ""))
    return 1 if bad else 0
