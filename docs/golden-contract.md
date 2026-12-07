# Golden path contract

How a golden path is proven. Every path in `golden/registry.yaml` meets all of this; `python -m golden ci` checks it.

## 1. One owner per concept

Shared concepts have exactly one owner module; everything else calls it. The ast-grep rules in `lint/rules/` enforce this.

| Concept | Owner |
|---|---|
| Names that become paths, commands, containers, YAML keys | `dlab/names.py` |
| `.env` parsing | `dlab/envfile.py` |
| Recursive deletes and atomic writes | `dlab/fs_atomic.py` |
| Parallel agent YAML: fields, defaults, validation, rendering | `dlab/parallel_config.py` + `dlab/data/parallel_agent.schema.json` |
| Default model | `dlab.config.DEFAULT_MODEL` |
| opencode log parsing | `dlab/logs.py` |

When you replace a duplicate, move every caller onto the owner and delete the old code. Do not leave a shim.

## 2. Formal spec (TLA+), with a broken twin

- The spec lives at `golden/specs/<spec>/<Module>.tla`, and its model config at `<Module>.cfg`. Both names come from the registry.
- The spec models the path's state machine: the states, the actions that move between them, and the safety and liveness properties users rely on.
- `<Module>_broken.cfg` checks the same module with one assumption removed or one bad action enabled. The usual mechanism is a `CONSTANT` flag that the correct config sets to `FALSE`. TLC must then report a violation of the property named in the registry's `must_violate`. This proves the property is not vacuous.
- Keep models small: TLC must finish in under 20 seconds.
- Run `python -m golden tlc <spec>`. It checks that the correct config passes and that the broken config is caught.

## 3. Conformance: spec ↔ code

- The code exposes its transition relation as data, for example a module-level `TRANSITIONS: frozenset[tuple[str, str]]` next to the state type. The code uses this table at run time to refuse illegal moves (raise `ValueError` with a `Fix:`).
- `test_conformance.py` asserts:

  ```python
  golden.tlc.transitions(tla, cfg, "<var>") == code.TRANSITIONS
  ```

  The first set is computed from TLC's full reachable state graph. If either side drifts, the test fails.
- Where the spec has more than one variable, project it onto the variable(s) the code stores.

## 4. End-to-end test: a seeded, real run

- `test_e2e.py` drives the path's real entry point the way a user does: the CLI function or subprocess, a real filesystem in `tmp_path`, and real subprocesses.
- Use the `fake_opencode` fixture (`tests/golden/conftest.py`) instead of the model. It is a real executable on `PATH` that records every call.
- Use local mode (`--no-sandboxing`) when the path does not need Docker. A test that genuinely needs Docker declares `@pytest.mark.requires("docker")`.
- **Recorded writes:** the code persists its state transitions (for example a `history` list in the state file). The e2e test reads what was actually written and asserts that every consecutive pair is in the TLC-derived transition set. This checks the real recorded writes against the spec.
- Mark every golden test `@pytest.mark.golden("G<n>")`.

## 5. Fuzz tests at every input boundary

- `test_fuzz.py` uses Hypothesis on every boundary where outside text enters: CLI args, config YAML, names, prompts, `.env`, log lines and JSON data.
- Generate hostile inputs: path traversal (`../`, absolute paths), shell metacharacters (`;`, `$()`, backticks), newline and YAML key injection, NUL bytes, prompt-injection text, huge or deeply nested values, and logic attacks (scores out of range, unknown ids).
- Each hostile input must end in one of two ways:
  - it is rejected with a `ValueError` whose message contains `Fix:`;
  - it is handled literally, with no side effects outside the target. For example, the prompt reaches opencode as one unchanged argv element, as the fake's record shows.
- Every boundary also has a property test showing that **valid** generated input passes.
- Use `@settings(max_examples=...)` with values small enough that the whole file runs in under 15 seconds, and use `derandomize=True` so results are reproducible.

## 6. Laws you cannot bypass

- No `noqa`, `type: ignore`, `pragma: no cover`, `nosec` or other disable comments. No skip, skipif, xfail or importorskip. No `.only` or `.skip` in TS tests. `python -m golden guard` fails on all of these.
- Declare an external need with `@pytest.mark.requires(...)`: `docker`, `bun`, `java`, `node`, `git`, or `secret:NAME` for paid credentials. Golden proofs never need a secret.
- `ruff check` and `ast-grep scan` must be clean for every file you own.
- No mocks (repo rule). Use real implementations, real subprocesses and the fake opencode executable.
- Error messages say what is wrong and end with `Fix: <what to do>`.
- Style: full type annotations, NumPy docstrings, imports at the top of the file, functions over classes.
