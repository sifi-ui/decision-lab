"""Golden path CLI.

    python -m golden list                       registry summary
    python -m golden affected [--base REF]      which paths a change touches
    python -m golden test [--base REF | --all | --path ID ...]
    python -m golden tlc [SPEC ...]             check specs pass and broken variants fail
    python -m golden drift                      fail if modeled code changed without its spec
    python -m golden guard                      disable comments, skips, bypass flags, guard edits
    python -m golden check                      registry integrity
    python -m golden lock [--specs] [--guards]  refresh locks (specs must pass TLC first)
    python -m golden ci [--base REF]            everything CI runs, in order
    python -m golden prove [--base REF]         affected specs + tests only (no locks)
    python -m golden selftest [NAME ...]        plant known regressions; prove CI catches each
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from golden import guard, registry, selftest, tlc

ROOT: Path = registry.ROOT


def cmd_list(_: argparse.Namespace) -> int:
    reg = registry.load()
    for pid, p in reg["paths"].items():
        print(f"{pid:4} {p['title']:<44} specs={','.join(p.get('specs', [])) or '-'}  entry={p['entry']}")
    return 0


def _affected(base: str | None) -> dict[str, Any]:
    return registry.affected(registry.changed_files(base or os.environ.get("GOLDEN_BASE", "origin/main")))


def cmd_affected(a: argparse.Namespace) -> int:
    print(json.dumps(_affected(a.base), indent=2))
    return 0


def check_specs(ids: list[str]) -> list[str]:
    """Each spec must pass; each broken variant must fail on its named property."""
    reg = registry.load()
    failures: list[str] = []
    for sid in ids:
        s = reg["specs"][sid]
        res = tlc.run(ROOT / s["module"], ROOT / s["config"])
        print(f"[tlc] {sid}: {'pass' if res.passed else 'FAIL'}")
        if not res.passed:
            failures.append(f"spec {sid}: TLC found an error in the correct model.\n{res.output[-1500:]}\n"
                            f"    Fix: the spec and the code disagree or the spec has a bug; fix whichever is wrong.")
        for b in s.get("broken", []):
            res = tlc.run(ROOT / b.get("module", s["module"]), ROOT / b["config"])
            ok: bool = b["must_violate"] in res.violated
            print(f"[tlc] {sid} broken {Path(b['config']).name}: "
                  f"{'caught ' + b['must_violate'] if ok else 'NOT CAUGHT ' + str(res.violated)}")
            if not ok:
                failures.append(
                    f"spec {sid}: broken variant {b['config']} must violate {b['must_violate']} but TLC "
                    f"reported {res.violated or 'no violation'}.\n    Fix: the check has gone blind; restore "
                    f"the property in the spec or the bug in the broken config so TLC catches it.")
    return failures


def cmd_tlc(a: argparse.Namespace) -> int:
    ids = a.specs or list(registry.load()["specs"])
    return _report(check_specs(ids))


def check_drift() -> list[str]:
    lock = registry.read_lock(registry.DRIFT_LOCK)
    failures: list[str] = []
    for sid, now in registry.drift_state().items():
        was = lock.get(sid)
        spec = registry.load()["specs"][sid]
        if was is None:
            failures.append(f"spec {sid}: not in golden/drift.lock.json.\n    Fix: run `python -m golden lock --specs`.")
        elif now["models"] != was["models"] and now["spec"] == was["spec"]:
            failures.append(
                f"spec {sid}: code it models changed ({', '.join(spec['models'])}) but the spec did not.\n"
                f"    Fix: update {spec['module']} to model the change (or confirm it is unaffected by "
                f"adjusting the spec's comment that records the modeled behaviour), run "
                f"`python -m golden tlc {sid}`, then `python -m golden lock --specs`.")
        elif now != was:
            failures.append(f"spec {sid}: spec and code changed; lock is stale.\n"
                            f"    Fix: run `python -m golden tlc {sid}` then `python -m golden lock --specs`.")
    return failures


def cmd_drift(_: argparse.Namespace) -> int:
    return _report(check_drift())


def check_registry() -> list[str]:
    reg = registry.load()
    failures: list[str] = []
    files = registry.tracked_files()
    for pid, p in reg["paths"].items():
        for key in ("title", "entry", "state", "owners", "tests"):
            if key not in p:
                failures.append(f"path {pid}: missing '{key}'. Fix: add it in golden/registry.yaml.")
        for kind in ("e2e", "conformance", "fuzz"):
            if not p.get("tests", {}).get(kind):
                failures.append(f"path {pid}: no {kind} test. Fix: add one and list it under tests.{kind}.")
        for f in registry.path_test_files(p):
            if not (ROOT / f).is_file():
                failures.append(f"path {pid}: test file {f} does not exist. Fix: create it or fix the path.")
        for g in p.get("owners", []):
            if not any(registry.matches(f, [g]) for f in files):
                failures.append(f"path {pid}: owner glob '{g}' matches no file. Fix: correct the glob.")
        for sid in p.get("specs", []):
            if sid not in reg["specs"]:
                failures.append(f"path {pid}: unknown spec '{sid}'. Fix: define it under specs.")
        entry_file = p.get("entry", "").split("::")[0]
        if entry_file and not (ROOT / entry_file).is_file():
            failures.append(f"path {pid}: entry file {entry_file} missing. Fix: point entry at the real file.")
    for sid, s in reg["specs"].items():
        for f in registry.spec_files(s) + s["models"]:
            if not (ROOT / f).is_file():
                failures.append(f"spec {sid}: {f} does not exist. Fix: create it or fix the path.")
        if not s.get("broken"):
            failures.append(f"spec {sid}: no broken variant. Fix: add one that must fail (ADR-0003).")
    owned = [g for p in reg["paths"].values() for g in p.get("owners", [])] + reg["core"] + reg.get("not_golden", [])
    for f in files:
        if registry.matches(f, ["dlab/**/*.py", "dlab/**/*.ts"]) and not registry.matches(f, owned):
            failures.append(f"{f}: production code owned by no golden path.\n    Fix: add it to the owning "
                            f"path's owners in golden/registry.yaml, or to not_golden with a reason.")
    return failures


def cmd_check(_: argparse.Namespace) -> int:
    return _report(check_registry())


def cmd_guard(_: argparse.Namespace) -> int:
    return _report(guard.scan() + guard.check_guard_lock())


def cmd_lock(a: argparse.Namespace) -> int:
    do_specs, do_guards = a.specs or not a.guards, a.guards or not a.specs
    if do_specs:
        failures = check_specs(list(registry.load()["specs"]))
        if failures:
            return _report(failures + ["Lock not written. Fix the specs first."])
        registry.write_lock(registry.DRIFT_LOCK, registry.drift_state())
        print(f"wrote {registry.DRIFT_LOCK.relative_to(ROOT)}")
    if do_guards:
        registry.write_lock(registry.GUARD_LOCK, registry.guard_state())
        print(f"wrote {registry.GUARD_LOCK.relative_to(ROOT)}")
    return 0


def test_targets(paths: list[str]) -> list[str]:
    reg = registry.load()
    files: list[str] = []
    for pid in paths:
        files += registry.path_test_files(reg["paths"][pid])
    return sorted(set(files))


def cmd_test(a: argparse.Namespace) -> int:
    if a.all:
        paths, full = list(registry.load()["paths"]), True
    elif a.path:
        paths, full = a.path, False
    else:
        aff = _affected(a.base)
        paths, full = aff["paths"], aff["full"]
    # A full run uses pyproject's testpaths (golden code only; not_golden packs are excluded).
    targets = [] if full else test_targets(paths)
    print(f"[golden] paths: {', '.join(paths) or 'none'}{' (full run: core changed)' if full else ''}")
    if not full and not targets:
        print("[golden] no golden path touched; nothing to run.")
        return 0
    return subprocess.run([sys.executable, "-m", "pytest", "-q", *targets], cwd=ROOT).returncode


def cmd_ci(a: argparse.Namespace) -> int:
    failures = check_registry() + guard.scan() + guard.check_guard_lock() + check_drift()
    if failures:
        return _report(failures)
    return cmd_prove(a)


def cmd_prove(a: argparse.Namespace) -> int:
    """Behavioural proofs only (TLC on affected specs + affected tests), ignoring the locks."""
    aff = _affected(a.base)
    reg = registry.load()
    specs = sorted({s for pid in aff["paths"] for s in reg["paths"][pid].get("specs", [])})
    if specs and (failures := check_specs(specs)):
        return _report(failures)
    a.all, a.path = aff["full"], None
    return cmd_test(a)


def cmd_selftest(a: argparse.Namespace) -> int:
    return selftest.run(a.names or None, Path(a.report) if a.report else None)


def _report(failures: list[str]) -> int:
    for f in failures:
        print(f"FAIL {f}", file=sys.stderr)
    print(f"[golden] {'OK' if not failures else str(len(failures)) + ' failure(s)'}",
          file=sys.stderr if failures else sys.stdout)
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="golden", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("affected", "ci", "prove"):
        sub.add_parser(name).add_argument("--base")
    t = sub.add_parser("test")
    t.add_argument("--base")
    t.add_argument("--all", action="store_true")
    t.add_argument("--path", nargs="*")
    sub.add_parser("tlc").add_argument("specs", nargs="*")
    for name in ("drift", "guard", "check"):
        sub.add_parser(name)
    lk = sub.add_parser("lock")
    lk.add_argument("--specs", action="store_true")
    lk.add_argument("--guards", action="store_true")
    st = sub.add_parser("selftest")
    st.add_argument("names", nargs="*")
    st.add_argument("--report")
    a = ap.parse_args()
    return {"list": cmd_list, "affected": cmd_affected, "test": cmd_test, "tlc": cmd_tlc, "drift": cmd_drift,
            "guard": cmd_guard, "check": cmd_check, "lock": cmd_lock, "ci": cmd_ci,
            "prove": cmd_prove, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
