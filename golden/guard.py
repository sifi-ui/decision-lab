"""Unskippable guards: no disable comments, no skipped tests, no bypass flags, no silent guard edits.

Each rule names the fix in its failure message. The patterns are assembled from
pieces so this file never matches its own rules.
"""
import re
from dataclasses import dataclass
from pathlib import Path

from golden import registry

CODE_GLOBS: list[str] = ["dlab/**/*.py", "dlab/**/*.ts", "golden/**/*.py", "tests/**/*.py",
                         "tests/**/*.ts", "decision-packs/**/*.py", "decision-packs/**/*.ts"]
PIPELINE_GLOBS: list[str] = [".github/**", "Makefile", "scripts/**", "lint/**", "sgconfig.yml",
                             "pyproject.toml", "tests/conftest.py", "tests/golden/conftest.py"]
SELF: str = "golden/guard.py"
NQ: str = "no" + "qa"


@dataclass(frozen=True)
class Rule:
    """One forbidden pattern and how to fix it."""

    name: str
    pattern: re.Pattern[str]
    fix: str


CODE_RULES: list[Rule] = [
    Rule("lint-disable-comment",
         re.compile(r"#\s*(?:ruff:\s*)?" + NQ + r"\b|#\s*type:\s*ignore|#\s*pylint:\s*disable"
                    r"|ast-grep-ignore|eslint-disable|@ts-(?:ignore|nocheck|expect-error)"
                    r"|#\s*pragma:\s*no\s*cover|#\s*nosec\b"),
         "Remove the disable comment and fix the code the rule flagged. ADR-0004: the linter is "
         "unbypassable. If the rule itself is wrong, change it in lint/ through a reviewed guard change."),
    Rule("skipped-test",
         re.compile(r"pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.(?:skip|xfail|importorskip)\s*\("
                    r"|unittest\.(?:skip|skipIf|skipUnless|expectedFailure)\b"
                    r"|\b(?:it|test|describe)\.(?:skip|only|todo)\s*\("),
         "Delete the skip and make the test pass. A test that needs Docker or a key declares "
         "@pytest.mark.requires('docker'|'<ENV_VAR>'); CI provides those and fails if they are missing."),
]
PIPELINE_RULES: list[Rule] = [
    Rule("bypass-flag",
         re.compile(r"--no-verify|continue-on-error:\s*true|\|\|\s*true\b|--exit-zero|-p\s+no:|--deselect"
                    r"|--ignore[= ]tests|PYTEST_ADDOPTS|\bSKIP=|GOLDEN_SKIP|--no-golden|-k\s+[\"']?not\b"
                    r"|--lf\b|--sw\b|--maxfail|if:\s*false|--disable-warnings"),
         "Remove the bypass. Guards and tests run in full on every change they apply to (ADR-0003, ADR-0004)."),
]


def scan(files: list[str] | None = None) -> list[str]:
    """Return one failure message per violation in ``files`` (default: every tracked file)."""
    files = registry.tracked_files() if files is None else files
    exempt: list[str] = registry.load().get("not_golden", [])
    failures: list[str] = []
    for f in files:
        if f == SELF or registry.matches(f, exempt):
            continue
        rules: list[Rule] = (CODE_RULES if registry.matches(f, CODE_GLOBS) else []) + \
                            (PIPELINE_RULES if registry.matches(f, PIPELINE_GLOBS) else [])
        if not rules:
            continue
        path: Path = registry.ROOT / f
        if not path.is_file():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for r in rules:
                if r.pattern.search(line):
                    failures.append(f"{f}:{n}: [{r.name}] {line.strip()[:120]}\n    Fix: {r.fix}")
    return failures


def check_guard_lock() -> list[str]:
    """Fail when a guard file changed but golden/guard.lock.json was not deliberately refreshed."""
    lock: dict[str, str] = registry.read_lock(registry.GUARD_LOCK)
    now: dict[str, str] = registry.guard_state()
    failures: list[str] = []
    for f in sorted(set(lock) | set(now)):
        if lock.get(f) != now.get(f):
            state: str = "added" if f not in lock else "deleted" if f not in now else "edited"
            failures.append(
                f"{f}: [guard-edited] guard file {state} without a reviewed lock update.\n"
                f"    Fix: if this guard change is intended, run `python -m golden lock --guards` and "
                f"commit golden/guard.lock.json; CODEOWNERS review is required for it to merge.")
    return failures
