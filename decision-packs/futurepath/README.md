# FuturePath decision-pack

Reviews a development plan, programme, policy or evaluation with the FuturePath framework. Each review is then fed back into the framework's benchmark, so the framework is tested and hill-climbed as it is used.

## Run

```bash
dlab --dpack decision-packs/futurepath \
  --data decision-packs/futurepath/example-data \
  --env-file .env \
  --prompt "Review this appraisal. The decision is whether to approve Phase 2 as proposed."
```

`example-data/` holds a fictional appraisal for testing. For a real review, point `--data` at the case documents.

## What happens

1. **Inventory.** The orchestrator reads `data/` and records each document's institutional position. It also lists whose voice is absent.
2. **Fit.** `futurepath_lib.lab run` fits the current framework from the bundled benchmark. The resulting probes are what the review must answer.
3. **Parallel pillar review.** `pillar-reviewer` instances answer groups of probes, with a citation for every evidence claim. A probe the documents can't settle is marked `not established`.
4. **Parallel adversaries.** Three `adversary` instances attack the draft, each through one lens: power and correction, cost incidence and boundaries, attribution and transfer.
5. **One optional targeted follow-up round**, then a conflict check that sorts each disagreement as evidential, inferential or a value choice.
6. **Feed the benchmark.** The review becomes a proposed held-out case. Any mechanism the vocabulary lacks becomes a proposed probe. `check-case` reports whether the case breaks the current framework, and the lab re-climbs with the additions.
7. **Reports.** `report.md` is for the decision-maker and `technical_report.md` is the audit trail. Results from the lab before and after go in `lab/baseline/` and `lab/climbed/`, each with a `report.html`.

## Layout

| Path | Contents |
|------|----------|
| `docker/futurepath_lib/lab.py` | Input validation, evaluator, holdout-gated hill-climber, train/test validation, CLI, the canonical `COMMANDS` list |
| `docker/futurepath_lib/render_html.py` | HTML report from a lab run; every value from `result.json` is escaped |
| `docker/futurepath_lib/data/` | Pillars, Conversion links, the 2024 seed framework, probe pool, benchmark cases, and the report's static text (`report.json`) |
| `opencode/agents/` | `orchestrator`, `pillar-reviewer`, `adversary` |
| `opencode/parallel_agents/` | Parallel configs and consolidator prompts for the two subagents |
| `opencode/skills/futurepath-method/` | Evidence discipline, traps, and the case/probe JSON formats |
| `tests/` | Library tests and the G7 golden tests (`tests/golden/`): `python -m pytest decision-packs/futurepath/tests` |

## The lab

The lab commands are defined once, in `COMMANDS` in `docker/futurepath_lib/lab.py` (`python -m futurepath_lib.lab --help`); the `futurepath-method` skill lists them with the case and probe formats. `tests/test_commands.py` checks that every command written in this pack parses against the real CLI.

- **Validation.** Every pillar, link, probe and case is validated before scoring: types, the `split` (`train`, `test`), `kind` and probe `type` enums, known pillar and link ids, at least one mechanism per case, and ids unique across seed probes, pool probes and cases. Bad input stops the run with a message ending in `Fix:`. Every score lies in [0, 1].
- **Hill-climb.** Each step proposes add/remove moves best-first by score on the dev (`train`) cases. A move is accepted only if the dev score improves strictly and coverage of the holdout (`test`) cases does not drop; otherwise it is rejected. The climb stops when the best remaining move does not improve dev. The holdout gate uses mechanism coverage rather than the composite score, because the link, pillar and parsimony terms do not depend on cases. The final fit on all cases has no holdout.
- **Recorded history.** Every proposal is logged in `result.json` (`log_train`, `log_final`) with its `phases`. Concatenated, they follow `lab.TRANSITIONS` (`start → proposed → scored → accepted | rejected → … → done`), which is checked at run time and against the TLA+ model in `golden/specs/benchmark/`.

Because the holdout gates the climb, held-out coverage is no longer an untouched estimate; the report says so.

## Growing the benchmark

Proposed cases and probes from runs stay in each work directory. To keep one, review it, then append it to `docker/futurepath_lib/data/cases.json` or `pool.json` and rebuild with `--rebuild`. Put hard cases in the `test` split. The benchmark is only useful if it contains cases that break the framework.

## Limits

The lab scores whether a framework *names* the mechanisms each case needs. It does not score whether a review reaches the right verdict. The mechanism tags are hand-assigned. The `illustrative` cases are hypotheticals.
