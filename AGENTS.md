# AGENTS.md

`dlab` runs opencode agents on decision-packs (Docker or local), fans out parallel agents, and lets you observe the sessions. Seven user journeys, the **golden paths**, are locked: no change may break them, and CI proves it.

## Done means

```bash
python -m golden ci          # exit 0 = done. It runs everything CI runs:
                             # registry, guard, drift lock, TLC on affected specs, affected tests
ruff check . && ast-grep test --skip-snapshot-tests && ast-grep scan --error
```

If you changed a golden path, its five proofs pass (ADR-0003):
- a TLA+ spec;
- its broken twin, which TLC must reject;
- a conformance test (spec transitions == code `TRANSITIONS`);
- one end-to-end test;
- fuzz tests.

Every failure message ends with `Fix:`. Do what it says.

## Where things are

| What | Where |
|---|---|
| Golden paths, their owner files, specs, tests | [`golden/registry.yaml`](golden/registry.yaml) |
| The laws (one path per journey, one owner per concept, proofs gate changes, guards can't be bypassed) | [`docs/adr/`](docs/adr/README.md) |
| How a path is proven (spec, broken twin, conformance, e2e, fuzz) | [`docs/golden-contract.md`](docs/golden-contract.md) |
| TLA+ specs | `golden/specs/<spec>/` |
| Golden tests | `tests/golden/g<n>_<name>/`, `decision-packs/futurepath/tests/golden/` |
| Lint laws and their proof fixtures | `lint/rules/`, `lint/rule-tests/` |
| Architecture, CLI usage, known hacks | [`docs/architecture.md`](docs/architecture.md), [`docs/cli-reference.md`](docs/cli-reference.md) |

## Commands

```bash
python -m pip install -e ".[dev]"        # use the venv/ virtualenv
python -m golden list                    # the golden paths
python -m golden affected                # which paths your diff touches (vs origin/main)
python -m golden test                    # tests for the affected paths only; --all for everything
python -m golden tlc [SPEC]              # model-check specs and their broken twins
python -m golden lock --specs            # after updating a spec for a code change (TLC must pass)
python -m golden lock --guards           # after a deliberate guard-file edit (needs CODEOWNERS review)
python -m golden selftest                # plant known regressions; prove the gate catches each
dlab --dpack <dir> --data <files> --prompt "..." [--no-sandboxing]
```

## Rules the checks cannot see

- Put new code in the path that owns it (`golden/registry.yaml`). Reuse the owner of a concept and do not re-implement it. If you find a duplicate, move its callers onto the owner and delete the duplicate.
- Tests use real implementations, real subprocesses and the fake `opencode` in `tests/golden/fakes/`. No mocks. A test that needs Docker, bun, java or a secret declares it with `@pytest.mark.requires(...)` and is never skipped.
- Code style:
  - full type annotations;
  - NumPy docstrings;
  - imports at the top;
  - functions over classes;
  - config as plain dicts loaded from YAML.
- Agent prompts in `decision-packs/*/opencode/agents/*.md` use `<PLACEHOLDER>`s, never hard-coded values.
- When behaviour changes, update the matching doc in `docs/`. Do not add rules to this file that code could check: add a lint rule or a golden check instead.
