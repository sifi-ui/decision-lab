---
name: FuturePath Method
description: Evidence discipline for reviewing development plans and programmes with the FuturePath framework. Covers the evidence/inference/value split, the ten Conversion Framework links, the resource-and-liability account, citation rules, the recurring traps, and the probe/case JSON formats used by futurepath_lib. Use for any FuturePath review, adversarial pass or benchmark update.
---

# FuturePath Method

FuturePath asks how resources and commitments become durable public value. It also asks what that conversion takes from other parts of society, and who can challenge or correct the result.

## 1. Three kinds of statement, kept apart

Label every statement in a review as one of:

| Label | Meaning | Requirement |
|-------|---------|-------------|
| `evidence` | What a source document shows | Cite document and location (page, section, table, row) |
| `inference` | What we conclude from evidence | Name the mechanism, the rival explanation considered, and what would prove it wrong |
| `value` | What we judge desirable | Say whose purpose it serves and who decided |

A value commitment can be strong and explicit. It must never be presented as evidence. An inference without a falsifier is not an inference. It is an assertion: drop it or relabel it as an open question.

## 2. Conversion Framework links

Every finding attaches to one link:

`resources_commitments` → `recognition` → `access` → `activation` → `transformation` → `outputs` → `outcomes` → `distribution` → `durability_remedy` → `future_capacity`

A plan can be strong at one link and broken at another. Report the weakest link, not an average.

Separate three things:
- **Conversion process**: the activities and relationships that turn resources into results.
- **Conversion performance**: what specified people actually got over a specified period.
- **Conversion capability**: whether the ability to reproduce the result survives the end of exceptional support.

## 3. Resource-and-liability account

For the intervention under review, ask:
- Who supplies money, land, labour, time and risk-bearing?
- Who receives the gains?
- When do obligations fall due, and which level of government holds them?
- What capacity remains elsewhere afterwards?

At each level, ask: who holds authority, who must act, who pays, and who can require correction? Where these actors differ, name the arrangement that connects them. If none exists, that is a finding.

## 4. Recurring traps

| Trap | The discipline |
|------|----------------|
| The pilot succeeded, so scale it | Check site selection, exceptional effort, and whether ordinary districts can reproduce it |
| More auditable funding means better delivery | Check whether earmarks block routine operation and maintenance |
| The system corrected itself, so it is adaptive | Measure the original error, its cost, the delay, and who bore it |
| Outcomes prove the institutions worked | Define causes independently of outcomes; test rival explanations (extra resources, selection, external demand, leadership) |
| Low returns mean the training was poor | Check whether firms can use the skills, and whether results payments invite misreporting |
| More dashboards mean better governance | Ask what frontline staff can do, what residents must do, and whether the problem gets resolved |
| A fiscal saving is efficiency | Check for costs shifted to household payments and unpaid time |
| A low ratio shows low effort | Check inherited structure, market scale and historical incorporation first |
| Train the staff and the rules will work | Check whether the agency can enforce conditions against powerful beneficiaries |
| It worked inside the boundary | Widen the boundary wherever a dependency or displaced cost could change the verdict |

## 5. When correction is blocked

If a failure is known but uncorrected, classify the barrier. Do not infer obstruction from poor results alone; obstruction needs evidence about actors and decisions.
1. The relevant actors do not understand the problem.
2. They understand it but lack the means to act.
3. They disagree over purposes or acceptable trade-offs.
4. Some actors benefit from the current arrangement.
5. Change imposes losses that no credible agreement addresses.

## 6. Source position

Record each document's institutional position: central authority, local implementer, researcher, firm, worker, resident or affected community, external partner. Twenty copies of one official statement count as one claim. Name whose experience is absent from the evidence base. An absent voice is a limit on the conclusions, not a detail.

## 7. Benchmark formats (futurepath_lib)

Commands (the canonical list is `COMMANDS` in `futurepath_lib/lab.py`; `python -m futurepath_lib.lab --help` prints it):
- `python -m futurepath_lib.lab run --out DIR [--extra-cases F ...] [--extra-probes F ...]` validates every input, climbs on the `train` split with the `test` split as a holdout gate, fits on all cases, and writes `result.json` and `framework.md`.
- `python -m futurepath_lib.lab vocab [--extra-probes F ...]` lists mechanism tags and the probes that detect them.
- `python -m futurepath_lib.lab check-case F [--extra-probes F ...]` reports whether proposed cases break the current framework.
- `python -m futurepath_lib.render_html DIR` writes `report.html`.

Invalid input stops the lab with a message ending in `Fix:`. Ids are snake_case (letters, digits, underscores, starting with a letter) and unique across seed probes, pool probes and cases. `split` is `train` or `test`; `kind` is `empirical`, `illustrative` or `review`; `pillar` and `link` must exist; a case lists at least one mechanism.

A proposed case file is a JSON list:

```json
[{"id": "<snake_case_id>", "split": "test", "kind": "review",
  "source": "<documents reviewed>", "summary": "<one sentence>",
  "trap": "<the naive conclusion this case tempts>",
  "mechanisms": ["<tag>", "<tag>"]}]
```

A proposed probe file is a JSON list:

```json
[{"id": "<snake_case_id>", "pillar": "<P1..P11>", "link": "<conversion link>",
  "type": "evidence|inference|value", "detects": ["<tag>"],
  "text": "<the diagnostic question>", "falsifier": "<required for inference>",
  "basis": "<source of the idea>"}]
```

Reuse existing tags wherever they fit. Coin a new tag only for a mechanism no existing tag describes, and pair every new tag with a proposed probe that detects it. Only list a mechanism in a case if the documents show it mattered there.
