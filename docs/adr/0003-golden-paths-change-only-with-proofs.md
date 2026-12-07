# ADR-0003: A golden path changes only with its proofs passing

Status: accepted

## Context
Tests that pass for the wrong reason, docs that drift from the code, and state machines that exist only in someone's head let regressions through review.

## Law
Each golden path has five proofs, and all of them must pass for any change that touches the path:
1. **A TLA+ spec**, model-checked by TLC.
2. **A broken twin config** that TLC must reject on the named property. This proves the property is not vacuous.
3. **A conformance test** asserting that the transitions TLC explores equal the transition table the code enforces at run time.
4. **One end-to-end test** that drives the real entry point on a seeded work dir and checks the recorded state writes against the spec.
5. **Fuzz tests** at every input boundary: hostile input is rejected with a `Fix:` message or handled literally, and valid input passes.

When modeled code changes, its spec must be revisited in the same change.

## Enforced by
`python -m golden ci`:
- registry completeness;
- the drift lock, which fails when modeled code changed but its spec did not;
- TLC on the affected specs and their broken twins;
- the affected paths' tests, or every test when `core` changed.

Under `GOLDEN_STRICT=1` (CI), a test whose declared need is missing fails rather than being deselected, and any run-time skip fails.

## Consequences
An unrelated change runs only the structural checks, which take seconds. A change to a path pays for that path's proofs, and a change to `core` pays for all of them.
