"""Pytest plugin for golden paths.

- ``@pytest.mark.golden("G1")`` tags a test with the golden path it proves.
- ``@pytest.mark.requires("docker", "bun", "ANTHROPIC_API_KEY", ...)`` declares an external need.
  Locally, a test whose need is missing is deselected and listed loudly at the end of the run.
  With ``GOLDEN_STRICT=1`` (CI) a missing need is a failure, and so is any skip at run time.
- ``"secret:NAME"`` declares a paid or private credential (e.g. a live model API key). CI cannot
  provide secrets to pull requests from forks, so a missing secret is deselected and reported even
  in strict mode. Golden path proofs never depend on a secret; they use the fake opencode.
"""
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

STRICT_ENV: str = "GOLDEN_STRICT"


@lru_cache(maxsize=None)
def available(resource: str) -> bool:
    """True when an external resource the test needs is present."""
    if resource == "docker":
        if not shutil.which("docker"):
            return False
        return subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    if resource in ("bun", "java", "git", "node"):
        return shutil.which(resource) is not None
    name: str = resource.removeprefix("secret:")
    if os.environ.get(name):
        return True
    env_file: Path = Path(__file__).resolve().parent.parent / ".env"
    return resource.startswith("secret:") and env_file.is_file() and any(
        line.startswith(f"{name}=") and line.split("=", 1)[1].strip()
        for line in env_file.read_text(encoding="utf-8").splitlines())


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "golden(path_id): test proves the named golden path")
    config.addinivalue_line("markers", "requires(*resources): test needs docker/bun/java or an env var")
    config._golden_missing = {}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    strict: bool = os.environ.get(STRICT_ENV) == "1"
    keep, drop = [], []
    for item in items:
        needs: list[str] = [r for m in item.iter_markers("requires") for r in m.args]
        missing: list[str] = [r for r in needs if not available(r)]
        if not missing:
            keep.append(item)
        elif strict and not all(r.startswith("secret:") for r in missing):
            item.user_properties.append(("golden_missing", missing))
            keep.append(item)
        else:
            drop.append(item)
            for r in missing:
                config._golden_missing.setdefault(r, []).append(item.nodeid)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_runtest_setup(item: pytest.Item) -> None:
    for name, value in item.user_properties:
        if name == "golden_missing":
            pytest.fail(f"requires {value} but this CI run does not provide it. "
                        f"Fix: provide {value} in .github/workflows/golden.yml.", pytrace=False)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    report = outcome.get_result()
    if os.environ.get(STRICT_ENV) == "1" and report.skipped:
        report.outcome = "failed"
        report.longrepr = (f"{item.nodeid} was skipped at run time. Skips are not allowed in CI "
                           f"(ADR-0003). Fix: make the test run, or declare its need with "
                           f"@pytest.mark.requires(...) and provide it in CI.")


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    missing: dict[str, list[str]] = getattr(config, "_golden_missing", {})
    if missing:
        tr = terminalreporter
        tr.section("golden: tests NOT run on this machine", sep="=", yellow=True, bold=True)
        for r, ids in sorted(missing.items()):
            how: str = ("set it in your environment or .env to run them" if r.startswith("secret:")
                        else "CI runs them with GOLDEN_STRICT=1")
            tr.write_line(f"{len(ids)} test(s) need {r!r}; {how}:")
            for nid in ids[:10]:
                tr.write_line(f"    {nid}")
