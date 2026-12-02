"""FuturePath Lab: test, hill-climb and deliver a development-analysis framework.

A framework is a set of diagnostic probes attached to FuturePath pillars and
Conversion Framework links. It is scored against benchmark cases, each listing
the mechanisms a competent analysis must surface. Hill-climbing adds or removes
probes from a curated pool; generalisation is checked on held-out cases.

Usage
-----
    python -m futurepath_lib.lab run --out DIR [--extra-cases F ...] [--extra-probes F ...]
    python -m futurepath_lib.lab vocab
    python -m futurepath_lib.lab check-case F [--extra-probes F ...]
"""
import argparse
import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
WEIGHTS = {"coverage": 0.60, "links": 0.15, "pillars": 0.10, "validity": 0.15, "per_probe": 0.005}
CASE_KEYS = ("id", "split", "kind", "source", "summary", "trap", "mechanisms")
PROBE_KEYS = ("id", "pillar", "link", "type", "detects", "text")


def load(name: str) -> list | dict:
    """Load a bundled data file.

    Parameters
    ----------
    name : str
        File name inside the package ``data/`` directory.

    Returns
    -------
    list | dict
        Parsed JSON.
    """
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def load_extra(paths: list[str], keys: tuple[str, ...]) -> list[dict]:
    """Load proposed cases or probes from JSON files, each holding a list.

    Parameters
    ----------
    paths : list[str]
        JSON files, each a list of records.
    keys : tuple[str, ...]
        Keys every record must carry.

    Returns
    -------
    list[dict]
        All records from all files.
    """
    out: list[dict] = []
    for p in paths:
        records = json.loads(Path(p).read_text(encoding="utf-8"))
        if not isinstance(records, list):
            raise ValueError(f"{p}: expected a JSON list of records")
        for rec in records:
            missing = [k for k in keys if k not in rec]
            if missing:
                raise ValueError(f"{p}: record {rec.get('id', '?')} is missing {missing}")
        out.extend(records)
    return out


def is_valid(p: dict) -> bool:
    """Inference probes must state what would falsify them; others must be typed."""
    if p["type"] not in ("evidence", "inference", "value"):
        return False
    if p["type"] == "inference" and not p.get("falsifier", "").strip():
        return False
    return True


def detected(probes: list[dict]) -> set[str]:
    """Mechanisms the framework can surface. Invalid probes surface nothing."""
    return {m for p in probes if is_valid(p) for m in p["detects"]}


def evaluate(probes: list[dict], cases: list[dict], links: list[str], pillars: list[dict]) -> dict:
    """Score a framework against cases.

    Parameters
    ----------
    probes : list[dict]
        The framework's probes.
    cases : list[dict]
        Benchmark cases with ``mechanisms``.
    links : list[str]
        Conversion Framework links.
    pillars : list[dict]
        FuturePath pillars.

    Returns
    -------
    dict
        Composite score, its components, and per-case coverage with missed mechanisms.
    """
    det = detected(probes)
    per_case = {}
    for c in cases:
        hit = [m for m in c["mechanisms"] if m in det]
        per_case[c["id"]] = {"coverage": len(hit) / len(c["mechanisms"]),
                             "missed": [m for m in c["mechanisms"] if m not in det]}
    coverage = sum(v["coverage"] for v in per_case.values()) / len(cases) if cases else 0.0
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


def hillclimb(start: list[dict], pool: list[dict], cases: list[dict], links: list[str],
              pillars: list[dict], max_steps: int = 200) -> tuple[list[dict], list[dict]]:
    """Steepest-ascent over add/remove moves. Deterministic.

    Returns
    -------
    tuple[list[dict], list[dict]]
        Final probes and the step log.
    """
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


def render_md(probes: list[dict], result: dict, pillars: list[dict]) -> str:
    """Render the framework as Markdown, grouped by pillar."""
    lines = ["# FuturePath — hill-climbed diagnostic framework", "",
             f"Score {result['score']} · mechanism coverage {result['coverage']:.0%} · "
             f"Conversion links {result['links']:.0%} · pillars {result['pillars']:.0%} · "
             f"{result['n_probes']} probes", ""]
    for pl in pillars:
        ps = [p for p in probes if p["pillar"] == pl["id"]]
        if not ps:
            continue
        lines += [f"## {pl['id']} {pl['name']}", f"_{pl['revision']}_", ""]
        for p in ps:
            lines.append(f"- `{p['id']}` **[{p['type']} · {p['link']}]** {p['text']}")
            if p.get("falsifier"):
                lines.append(f"  - Would be wrong if: {p['falsifier']}")
            if p.get("detects"):
                lines.append(f"  - Mechanisms: {', '.join(p['detects'])}")
        lines.append("")
    return "\n".join(lines)


def bundle(extra_cases: list[str], extra_probes: list[str]) -> dict:
    """Load bundled data plus any proposed cases and probes."""
    cases = load("cases.json") + load_extra(extra_cases, CASE_KEYS)
    pool = load("pool.json") + load_extra(extra_probes, PROBE_KEYS)
    ids = [c["id"] for c in cases] + [p["id"] for p in pool]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"Duplicate ids across bundled and proposed data: {dupes}")
    return {"pillars": load("pillars.json"), "links": load("links.json"),
            "seed": load("seed.json")["probes"], "pool": pool, "cases": cases}


def run(out: Path, extra_cases: list[str], extra_probes: list[str]) -> dict:
    """Validate on the train/test split, fit on all cases, write results to ``out``."""
    b = bundle(extra_cases, extra_probes)
    pillars, links, start, pool, cases = b["pillars"], b["links"], b["seed"], b["pool"], b["cases"]
    train = [c for c in cases if c["split"] == "train"]
    test = [c for c in cases if c["split"] == "test"]

    base_all = evaluate(start, cases, links, pillars)
    fit_train, log_train = hillclimb(start, pool, train, links, pillars)
    val = {"train": evaluate(fit_train, train, links, pillars),
           "test": evaluate(fit_train, test, links, pillars),
           "test_baseline": evaluate(start, test, links, pillars)}
    final, log_final = hillclimb(start, pool, cases, links, pillars)
    final_res = evaluate(final, cases, links, pillars)
    rejected = sorted({p["id"] for p in pool} - {p["id"] for p in final})
    undetectable = sorted({m for c in cases for m in c["mechanisms"]} - detected(pool))

    out.mkdir(parents=True, exist_ok=True)
    result = {"weights": WEIGHTS, "baseline": base_all, "validation": val, "log_train": log_train,
              "final": final_res, "log_final": log_final, "framework": final, "rejected": rejected,
              "undetectable": undetectable, "pillars": pillars, "cases": cases, "pool": pool}
    (out / "result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "framework.md").write_text(render_md(final, final_res, pillars), encoding="utf-8")

    print(f"baseline (all cases): score {base_all['score']}  coverage {base_all['coverage']:.0%}")
    print(f"validation  train: {val['train']['coverage']:.0%}  held-out test: {val['test']['coverage']:.0%}"
          f"  (seed on test: {val['test_baseline']['coverage']:.0%})")
    for cid, v in val["test"]["per_case"].items():
        if v["missed"]:
            print(f"   held-out miss {cid}: {v['missed']}")
    print(f"final (all cases): score {final_res['score']}  coverage {final_res['coverage']:.0%}"
          f"  probes {final_res['n_probes']}  steps {len(log_final) - 1}")
    if undetectable:
        print(f"MECHANISMS NO POOL PROBE DETECTS (propose new probes): {undetectable}")
    print(f"wrote {out / 'result.json'} and {out / 'framework.md'}")
    return result


def vocab(extra_probes: list[str]) -> None:
    """Print every known mechanism tag and the probes that detect it."""
    pool = load("pool.json") + load_extra(extra_probes, PROBE_KEYS)
    tags: dict[str, list[str]] = {}
    for c in load("cases.json"):
        for m in c["mechanisms"]:
            tags.setdefault(m, [])
    for p in pool:
        if is_valid(p):
            for m in p["detects"]:
                tags.setdefault(m, []).append(p["id"])
    for m in sorted(tags):
        print(f"{m}: {', '.join(tags[m]) or '(no probe)'}")


def check_case(path: str, extra_probes: list[str]) -> None:
    """Report whether proposed cases break the current framework (fitted on bundled cases)."""
    b = bundle([], extra_probes)
    final, _ = hillclimb(b["seed"], b["pool"], b["cases"], b["links"], b["pillars"])
    known = detected(b["pool"])
    for c in load_extra([path], CASE_KEYS):
        r = evaluate(final, [c], b["links"], b["pillars"])["per_case"][c["id"]]
        new = [m for m in c["mechanisms"] if m not in known]
        verdict = "BREAKS the current framework" if r["missed"] else "is covered by the current framework"
        print(f"{c['id']}: coverage {r['coverage']:.0%}; {verdict}")
        if r["missed"]:
            print(f"   missed: {r['missed']}")
        if new:
            print(f"   no pool probe detects: {new} (propose a probe with --extra-probes)")


def main() -> None:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(prog="futurepath_lib.lab", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="validate, hill-climb and write results")
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--extra-cases", nargs="*", default=[])
    r.add_argument("--extra-probes", nargs="*", default=[])
    v = sub.add_parser("vocab", help="list mechanism tags and the probes that detect them")
    v.add_argument("--extra-probes", nargs="*", default=[])
    c = sub.add_parser("check-case", help="test proposed cases against the current framework")
    c.add_argument("path")
    c.add_argument("--extra-probes", nargs="*", default=[])
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.out, a.extra_cases, a.extra_probes)
    elif a.cmd == "vocab":
        vocab(a.extra_probes)
    else:
        check_case(a.path, a.extra_probes)


if __name__ == "__main__":
    main()
