"""FuturePath Lab: test, hill-climb and deliver a development-analysis framework.

A framework is a set of diagnostic probes attached to FuturePath pillars and
Conversion Framework links. It is scored against benchmark cases, each listing
the mechanisms a competent analysis must surface. Hill-climbing adds or removes
probes from a curated pool; generalisation is checked on held-out cases.

Usage:
    python3 lab.py run        # validate on train/test split, fit on all, write runs/
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
RUNS = ROOT / "runs"

WEIGHTS = {"coverage": 0.60, "links": 0.15, "pillars": 0.10, "validity": 0.15, "per_probe": 0.005}


def load(name):
    return json.loads((DATA / name).read_text())


def is_valid(p):
    """Inference probes must state what would falsify them; others must be typed."""
    if p["type"] not in ("evidence", "inference", "value"):
        return False
    if p["type"] == "inference" and not p.get("falsifier", "").strip():
        return False
    return True


def detected(probes):
    """Mechanisms the framework can surface. Invalid probes surface nothing."""
    return {m for p in probes if is_valid(p) for m in p["detects"]}


def evaluate(probes, cases, links, pillars):
    det = detected(probes)
    per_case = {}
    for c in cases:
        hit = [m for m in c["mechanisms"] if m in det]
        per_case[c["id"]] = {"coverage": len(hit) / len(c["mechanisms"]),
                             "missed": [m for m in c["mechanisms"] if m not in det]}
    coverage = sum(v["coverage"] for v in per_case.values()) / len(cases)
    valid = [p for p in probes if is_valid(p)]
    link_cov = len({p["link"] for p in valid}) / len(links)
    pillar_cov = len({p["pillar"] for p in valid}) / len(pillars)
    validity = len(valid) / len(probes) if probes else 0.0
    w = WEIGHTS
    score = (w["coverage"] * coverage + w["links"] * link_cov + w["pillars"] * pillar_cov
             + w["validity"] * validity - w["per_probe"] * len(probes))
    return {"score": round(score, 4), "coverage": round(coverage, 4), "links": round(link_cov, 4),
            "pillars": round(pillar_cov, 4), "validity": round(validity, 4),
            "n_probes": len(probes), "per_case": per_case}


def hillclimb(start, pool, cases, links, pillars, max_steps=200):
    """Steepest-ascent over add/remove moves. Deterministic; returns probes and a step log."""
    current = list(start)
    cur = evaluate(current, cases, links, pillars)["score"]
    log = [{"step": 0, "move": "start", "probe": None, "score": cur}]
    candidates = {p["id"]: p for p in list(start) + list(pool)}
    for step in range(1, max_steps + 1):
        ids = {p["id"] for p in current}
        best = None
        for pid, p in candidates.items():
            if pid in ids:
                trial, move = [q for q in current if q["id"] != pid], "remove"
            else:
                trial, move = current + [p], "add"
            s = evaluate(trial, cases, links, pillars)["score"]
            if s > cur + 1e-9 and (best is None or s > best[0]):
                best = (s, move, pid, trial)
        if best is None:
            break
        cur, move, pid, current = best
        log.append({"step": step, "move": move, "probe": pid, "score": round(cur, 4)})
    return current, log


def render_md(probes, result, pillars):
    lines = ["# FuturePath — hill-climbed diagnostic framework", "",
             f"Score {result['score']} · mechanism coverage {result['coverage']:.0%} · "
             f"Conversion links {result['links']:.0%} · pillars {result['pillars']:.0%} · "
             f"{result['n_probes']} probes", ""]
    for pl in pillars:
        ps = [p for p in probes if p["pillar"] == pl["id"]]
        if not ps:
            continue
        lines += [f"## {pl['name']}", f"_{pl['revision']}_", ""]
        for p in ps:
            lines.append(f"- **[{p['type']} · {p['link']}]** {p['text']}")
            if p.get("falsifier"):
                lines.append(f"  - Would be wrong if: {p['falsifier']}")
            if p.get("basis"):
                lines.append(f"  - Basis: {p['basis']}")
        lines.append("")
    return "\n".join(lines)


def run():
    pillars, links, seed = load("pillars.json"), load("links.json"), load("seed.json")
    pool, cases = load("pool.json"), load("cases.json")
    train = [c for c in cases if c["split"] == "train"]
    test = [c for c in cases if c["split"] == "test"]
    start = seed["probes"]

    # 1. Baseline
    base_all = evaluate(start, cases, links, pillars)
    # 2. Validation: fit on train only, score on held-out test
    fit_train, log_train = hillclimb(start, pool, train, links, pillars)
    val = {"train": evaluate(fit_train, train, links, pillars),
           "test": evaluate(fit_train, test, links, pillars),
           "test_baseline": evaluate(start, test, links, pillars)}
    # 3. Final: fit on all cases
    final, log_final = hillclimb(start, pool, cases, links, pillars)
    final_res = evaluate(final, cases, links, pillars)
    rejected = sorted({p["id"] for p in pool} - {p["id"] for p in final})

    RUNS.mkdir(exist_ok=True)
    out = {"weights": WEIGHTS, "baseline": base_all, "validation": val, "log_train": log_train,
           "final": final_res, "log_final": log_final, "framework": final, "rejected": rejected,
           "pillars": pillars, "cases": cases}
    (RUNS / "result.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    (RUNS / "framework.md").write_text(render_md(final, final_res, pillars), encoding="utf-8")

    print(f"baseline (all cases): score {base_all['score']}  coverage {base_all['coverage']:.0%}")
    print(f"validation  train: {val['train']['coverage']:.0%}  held-out test: {val['test']['coverage']:.0%}"
          f"  (seed on test: {val['test_baseline']['coverage']:.0%})")
    for cid, v in val["test"]["per_case"].items():
        if v["missed"]:
            print(f"   held-out miss {cid}: {v['missed']}")
    print(f"final (all cases): score {final_res['score']}  coverage {final_res['coverage']:.0%}"
          f"  probes {final_res['n_probes']}  steps {len(log_final) - 1}")
    print(f"pool probes rejected: {rejected}")


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    else:
        print(__doc__)
