# ADR-0004: The guards cannot be bypassed

Status: accepted

## Context
Any agent, human or automated, under pressure to get green can do one of these:
- add `# noqa`;
- skip a test;
- add `|| true` to CI;
- loosen the lint config.

A guard that can be switched off by the change it is guarding guards nothing.

## Law
- **Disable comments are banned in all code.** This covers `noqa`, `type: ignore`, `pragma: no cover`, `nosec`, eslint and ts directives, and `ast-grep-ignore`.
- **Skips are banned in tests.** This covers skip, skipif, xfail, importorskip, and `.only`/`.skip`/`.todo` in TS. Declare an external need with `@pytest.mark.requires(...)` instead.
- **Bypass flags are banned in pipeline files.** This covers `--no-verify`, `continue-on-error`, `|| true`, `--exit-zero`, deselect/ignore flags and `PYTEST_ADDOPTS`, among others.
- **Guard files change only deliberately.** The guard files are `golden/**`, `lint/**`, `sgconfig.yml`, `.github/**`, `pyproject.toml`, the test conftests, `AGENTS.md` and `docs/adr/**`. Their hashes are pinned in `golden/guard.lock.json`. Changing one requires running `python -m golden lock --guards`, which makes the change visible in the diff, plus CODEOWNERS review.
- **Every guard failure message ends with `Fix:`** and the concrete remedy.

## Enforced by
- `python -m golden guard`, which runs the scan and the guard lock check.
- `ast-grep test`, which proves every lint rule still fires.
- `.github/CODEOWNERS`.
- Branch protection on `main`, which requires the `golden` check.

## Consequences
Getting green means fixing the cause. A rule that is genuinely wrong changes through a reviewed guard-file edit, never in passing.
