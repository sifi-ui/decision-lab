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
| `docker/futurepath_lib/lab.py` | Evaluator, steepest-ascent hill-climber, train/test validation, CLI |
| `docker/futurepath_lib/render_html.py` | HTML report from a lab run |
| `docker/futurepath_lib/data/` | Pillars, Conversion links, the 2024 seed framework, probe pool, benchmark cases |
| `opencode/agents/` | `orchestrator`, `pillar-reviewer`, `adversary` |
| `opencode/parallel_agents/` | Parallel configs and consolidator prompts for the two subagents |
| `opencode/skills/futurepath-method/` | Evidence discipline, traps, and the case/probe JSON formats |
| `tests/test_lab.py` | Library tests: `python -m pytest decision-packs/futurepath/tests` |

## Growing the benchmark

Proposed cases and probes from runs stay in each work directory. To keep one, review it, then append it to `docker/futurepath_lib/data/cases.json` or `pool.json` and rebuild with `--rebuild`. Put hard cases in the `test` split. The benchmark is only useful if it contains cases that break the framework.

## Limits

The lab scores whether a framework *names* the mechanisms each case needs. It does not score whether a review reaches the right verdict. The mechanism tags are hand-assigned. The `illustrative` cases are hypotheticals.
