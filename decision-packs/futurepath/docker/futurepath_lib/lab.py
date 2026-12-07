"""FuturePath Lab: test, hill-climb and deliver a development-analysis framework.

A framework is a set of diagnostic probes attached to FuturePath pillars and
Conversion Framework links. It is scored against benchmark cases, each listing
the mechanisms a competent analysis must surface. Hill-climbing adds or removes
probes from a curated pool. A move is kept only if the dev score improves and
holdout coverage does not regress (``accepts``). Every input is validated up
front (``validate``), so every score lies in [0, 1].

The commands are listed once, in ``COMMANDS``; ``python -m futurepath_lib.lab --help``
prints them.
"""
import argparse
import json
import re
from pathlib import Path

DATA: Path = Path(__file__).parent / "data"
WEIGHTS: dict[str, float] = {"coverage": 0.60, "links": 0.15, "pillars": 0.10, "validity": 0.15,
                             "per_probe": 0.005}
CASE_KEYS: tuple[str, ...] = ("id", "split", "kind", "source", "summary", "trap", "mechanisms")
PROBE_KEYS: tuple[str, ...] = ("id", "pillar", "link", "type", "detects", "text")
PROBE_OPTIONAL: tuple[str, ...] = ("falsifier", "basis")
PILLAR_KEYS: tuple[str, ...] = ("id", "name", "revision")
SPLITS: tuple[str, ...] = ("train", "test")
KINDS: tuple[str, ...] = ("empirical", "illustrative", "review")
TYPES: tuple[str, ...] = ("evidence", "inference", "value")
ID_RE: re.Pattern[str] = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
MAX_TEXT: int = 4000
EPS: float = 1e-9

# The one list of lab commands. README, skill, agents and report.html point here (tests/test_commands.py).
COMMANDS: dict[str, str] = {
    "run": "python -m futurepath_lib.lab run --out DIR [--extra-cases F ...] [--extra-probes F ...]",
    "vocab": "python -m futurepath_lib.lab vocab [--extra-probes F ...]",
    "check-case": "python -m futurepath_lib.lab check-case F [--extra-probes F ...]",
    "render": "python -m futurepath_lib.render_html DIR",
}

# Outcome of each hill-climb proposal; modelled by golden/specs/benchmark/Benchmark.tla (variable ``phase``).
TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    ("start", "proposed"), ("start", "done"),
    ("proposed", "scored"),
    ("scored", "accepted"), ("scored", "rejected"),
    ("accepted", "proposed"), ("accepted", "done"),
    ("rejected", "proposed"), ("rejected", "done"),
})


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


def _read_json(path: str) -> object:
    """Parse a user-supplied JSON file, refusing NaN and Infinity."""
    def no_constant(token: str) -> None:
        raise ValueError(f"{path}: {token} is not valid JSON. Fix: use a finite number or a string.")
    try:
        text: str = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: cannot read ({exc}). Fix: pass an existing UTF-8 JSON file.") from exc
    try:
        return json.loads(text, parse_constant=no_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON ({exc}). Fix: correct the JSON syntax.") from exc


def load_extra(paths: list[str], keys: tuple[str, ...]) -> list[dict]:
    """Load proposed cases or probes from JSON files, each holding a list of objects.

    Parameters
    ----------
    paths : list[str]
        JSON files, each a list of records.
    keys : tuple[str, ...]
        Keys every record must carry. Full validation happens in ``validate``.

    Returns
    -------
    list[dict]
        All records from all files.
    """
    out: list[dict] = []
    for p in paths:
        records = _read_json(p)
        if not isinstance(records, list):
            raise ValueError(f"{p}: expected a JSON list of records. Fix: wrap the records in [ ... ].")
        for i, rec in enumerate(records):
            if not isinstance(rec, dict):
                raise ValueError(f"{p}: record {i} is {type(rec).__name__}, not an object. "
                                 f"Fix: make every record a JSON object with keys {list(keys)}.")
            missing = [k for k in keys if k not in rec]
            if missing:
                raise ValueError(f"{p}: record {i} is missing {missing}. Fix: add those keys "
                                 f"(see the futurepath-method skill for the format).")
        out.extend(records)
    return out


def _bad(where: str, what: str, fix: str) -> ValueError:
    return ValueError(f"{where}: {what}. Fix: {fix}")


def _check_id(value: object, where: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise _bad(where, f"{value!r} is not a valid id",
                   "use 1-64 letters, digits or underscores, starting with a letter (snake_case)")
    return value


def _check_text(value: object, where: str, required: bool = True) -> None:
    if not isinstance(value, str):
        raise _bad(where, f"expected a string, got {type(value).__name__}", "give this field as a JSON string")
    if required and not value.strip():
        raise _bad(where, "is empty", "write the text")
    if len(value) > MAX_TEXT:
        raise _bad(where, f"is {len(value)} characters long", f"shorten it to at most {MAX_TEXT}")


def _check_keys(rec: object, required: tuple[str, ...], optional: tuple[str, ...], where: str) -> dict:
    if not isinstance(rec, dict):
        raise _bad(where, f"expected an object, got {type(rec).__name__}", f"give an object with keys {list(required)}")
    missing = [k for k in required if k not in rec]
    if missing:
        raise _bad(where, f"missing keys {missing}", "add them")
    unknown = sorted(set(rec) - set(required) - set(optional))
    if unknown:
        raise _bad(where, f"unknown keys {unknown}", f"remove them; allowed keys are {list(required + optional)}")
    return rec


def _check_enum(value: object, allowed: set[str] | tuple[str, ...], where: str, what: str) -> None:
    if not isinstance(value, str) or value not in allowed:
        raise _bad(where, f"unknown {what} {value!r}", f"use one of {sorted(allowed)}")


def _check_tags(value: object, where: str, allow_empty: bool) -> None:
    if not isinstance(value, list):
        raise _bad(where, f"expected a list of mechanism tags, got {type(value).__name__}", "give a JSON list")
    if not value and not allow_empty:
        raise _bad(where, "is empty, so coverage is undefined", "list at least one mechanism the case needs")
    for t in value:
        _check_id(t, f"{where} tag")
    if len(set(value)) != len(value):
        raise _bad(where, "lists a tag twice", "list each mechanism once")


def validate_pillars(pillars: object) -> set[str]:
    """Validate the pillar list and return the pillar ids."""
    if not isinstance(pillars, list) or not pillars:
        raise _bad("pillars", "expected a non-empty list", "restore data/pillars.json")
    ids: list[str] = []
    for i, pl in enumerate(pillars):
        _check_keys(pl, PILLAR_KEYS, (), f"pillar {i}")
        ids.append(_check_id(pl["id"], f"pillar {i} id"))
        _check_text(pl["name"], f"pillar {pl['id']} name")
        _check_text(pl["revision"], f"pillar {pl['id']} revision")
    if len(set(ids)) != len(ids):
        raise _bad("pillars", "duplicate pillar ids", "give every pillar a unique id")
    return set(ids)


def validate_links(links: object) -> set[str]:
    """Validate the Conversion Framework link list and return it as a set."""
    if not isinstance(links, list) or not links:
        raise _bad("links", "expected a non-empty list", "restore data/links.json")
    for link in links:
        _check_id(link, "link")
    if len(set(links)) != len(links):
        raise _bad("links", "duplicate links", "list every link once")
    return set(links)


def validate_probes(probes: object, where: str, pillar_ids: set[str], link_ids: set[str]) -> None:
    """Validate probes: types, enums, and that each pillar and link exists."""
    if not isinstance(probes, list):
        raise _bad(where, "expected a list of probes", "give a JSON list")
    for i, p in enumerate(probes):
        _check_keys(p, PROBE_KEYS, PROBE_OPTIONAL, f"{where} probe {i}")
        pid = _check_id(p["id"], f"{where} probe {i} id")
        at = f"{where} probe {pid}"
        _check_enum(p["pillar"], pillar_ids, at, "pillar")
        _check_enum(p["link"], link_ids, at, "link")
        _check_enum(p["type"], TYPES, at, "type")
        _check_tags(p["detects"], f"{at} detects", allow_empty=True)
        _check_text(p["text"], f"{at} text")
        for k in PROBE_OPTIONAL:
            if k in p:
                _check_text(p[k], f"{at} {k}", required=False)


def validate_cases(cases: object, where: str) -> None:
    """Validate cases: types, split and kind enums, and a non-empty mechanism list."""
    if not isinstance(cases, list):
        raise _bad(where, "expected a list of cases", "give a JSON list")
    for i, c in enumerate(cases):
        _check_keys(c, CASE_KEYS, (), f"{where} case {i}")
        cid = _check_id(c["id"], f"{where} case {i} id")
        at = f"{where} case {cid}"
        _check_enum(c["split"], SPLITS, at, "split (train is dev, test is the holdout)")
        _check_enum(c["kind"], KINDS, at, "kind")
        for k in ("source", "summary", "trap"):
            _check_text(c[k], f"{at} {k}")
        _check_tags(c["mechanisms"], f"{at} mechanisms", allow_empty=False)


def validate(b: dict) -> None:
    """Validate a whole bundle before any scoring.

    Parameters
    ----------
    b : dict
        Keys ``pillars``, ``links``, ``seed``, ``pool``, ``cases``.

    Raises
    ------
    ValueError
        On the first problem, with a ``Fix:``. Ids must be unique across seed probes,
        pool probes and cases, so no proposed record can shadow another.
    """
    pillar_ids = validate_pillars(b["pillars"])
    link_ids = validate_links(b["links"])
    validate_probes(b["seed"], "seed", pillar_ids, link_ids)
    validate_probes(b["pool"], "pool", pillar_ids, link_ids)
    validate_cases(b["cases"], "cases")
    ids = [p["id"] for p in b["seed"]] + [p["id"] for p in b["pool"]] + [c["id"] for c in b["cases"]]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise _bad("bundle", f"duplicate ids across seed, pool and cases: {dupes}",
                   "rename the proposed records so every id is unique")


def is_valid(p: dict) -> bool:
    """Inference probes must state what would falsify them; others must be typed."""
    if p["type"] not in TYPES:
        return False
    if p["type"] == "inference" and not p.get("falsifier", "").strip():
        return False
    return True


def detected(probes: list[dict]) -> set[str]:
    """Mechanisms the framework can surface. Invalid probes surface nothing."""
    return {m for p in probes if is_valid(p) for m in p["detects"]}


def _ratio(num: int, den: int) -> float:
    return num / den if den else 0.0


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
        Composite score in [0, 1], its components, and per-case coverage with missed
        mechanisms. Only known links and pillars earn credit.
    """
    det = detected(probes)
    per_case = {}
    for c in cases:
        hit = [m for m in c["mechanisms"] if m in det]
        per_case[c["id"]] = {"coverage": _ratio(len(hit), len(c["mechanisms"])),
                             "missed": [m for m in c["mechanisms"] if m not in det]}
    coverage = _ratio(sum(v["coverage"] for v in per_case.values()), len(cases)) if cases else 0.0
    valid = [p for p in probes if is_valid(p)]
    link_cov = _ratio(len({p["link"] for p in valid} & set(links)), len(links))
    pillar_cov = _ratio(len({p["pillar"] for p in valid} & {pl["id"] for pl in pillars}), len(pillars))
    validity = _ratio(len(valid), len(probes))
    w = WEIGHTS
    raw = (w["coverage"] * coverage + w["links"] * link_cov + w["pillars"] * pillar_cov
           + w["validity"] * validity - w["per_probe"] * len(probes))
    score = min(1.0, max(0.0, raw))
    return {"score": round(score, 4), "coverage": round(coverage, 4), "links": round(link_cov, 4),
            "pillars": round(pillar_cov, 4), "validity": round(validity, 4),
            "n_probes": len(probes), "per_case": per_case}


def accepts(dev_new: float, dev_cur: float, hold_new: float, hold_cur: float) -> bool:
    """The hill-climb acceptance rule: dev improves strictly and holdout does not regress."""
    return dev_new > dev_cur + EPS and hold_new >= hold_cur - EPS


def advance(history: list[str], phase: str) -> None:
    """Append ``phase`` to the run history if ``TRANSITIONS`` allows it.

    Raises
    ------
    ValueError
        If the move from the last recorded phase is not in ``TRANSITIONS``. A history
        always begins with ``"start"``.
    """
    prev: str | None = history[-1] if history else None
    if (prev, phase) not in TRANSITIONS:
        raise ValueError(f"illegal hill-climb transition {prev!r} -> {phase!r}. "
                         f"Fix: follow lab.TRANSITIONS (start -> proposed -> scored -> accepted|rejected).")
    history.append(phase)


def hillclimb(start: list[dict], pool: list[dict], cases: list[dict], links: list[str],
              pillars: list[dict], holdout: list[dict] | None = None,
              max_steps: int = 200) -> tuple[list[dict], list[dict]]:
    """Steepest ascent over add/remove moves, gated by holdout coverage. Deterministic.

    Each step ranks every move by dev score and proposes them best-first. A proposal is
    accepted if ``accepts`` holds; it is rejected if holdout coverage would drop (the next
    best move is then proposed) or if dev does not improve (the climb stops). The holdout
    gate uses mechanism coverage, not the composite score: the link, pillar and parsimony
    terms do not depend on cases, so a composite gate would veto every dev-only addition.

    Parameters
    ----------
    start, pool : list[dict]
        Starting probes and candidate probes. Ids must be unique across both.
    cases : list[dict]
        Dev cases the climb optimises.
    links, pillars : list
        Conversion links and pillars.
    holdout : list[dict] | None
        Cases whose coverage must not regress. None or empty disables the gate.
    max_steps : int
        Maximum number of accepted moves.

    Returns
    -------
    tuple[list[dict], list[dict]]
        Final probes and the log: one entry per proposal, plus ``start`` and ``stop``
        entries. Concatenating every entry's ``phases`` gives the recorded run history,
        each step checked against ``TRANSITIONS``.
    """
    holdout = holdout or []
    candidates = {p["id"]: p for p in list(start) + list(pool)}
    if len(candidates) != len(start) + len(pool):
        raise ValueError("start and pool share probe ids, so one would shadow the other. "
                         "Fix: give every probe a unique id.")
    current = list(start)
    cur = evaluate(current, cases, links, pillars)["score"]
    cur_hold = evaluate(current, holdout, links, pillars)["coverage"]
    history: list[str] = ["start"]
    log = [{"step": 0, "move": "start", "probe": None, "score": cur, "dev": cur, "holdout": cur_hold,
            "outcome": "start", "phases": ["start"]}]
    step = 0
    while step < max_steps:
        ids = {p["id"] for p in current}
        trials = []
        for pid, p in candidates.items():
            if pid in ids:
                trial, move = [q for q in current if q["id"] != pid], "remove"
            else:
                trial, move = current + [p], "add"
            trials.append((evaluate(trial, cases, links, pillars)["score"], move, pid, trial))
        trials.sort(key=lambda t: -t[0])
        accepted = False
        for s, move, pid, trial in trials:
            advance(history, "proposed")
            h = evaluate(trial, holdout, links, pillars)["coverage"]
            advance(history, "scored")
            ok = accepts(s, cur, h, cur_hold)
            outcome = "accepted" if ok else "rejected"
            advance(history, outcome)
            if ok:
                step, cur, cur_hold, current, accepted = step + 1, s, h, trial, True
            log.append({"step": step if ok else step + 1, "move": move, "probe": pid, "score": round(cur, 4),
                        "dev": round(s, 4), "holdout": round(h, 4), "outcome": outcome,
                        "reason": "" if ok else ("dev did not improve" if s <= cur + EPS else "holdout regressed"),
                        "phases": ["proposed", "scored", outcome]})
            if ok or s <= cur + EPS:
                break
        if not accepted:
            break
    advance(history, "done")
    log.append({"step": step, "move": "stop", "probe": None, "score": round(cur, 4), "dev": round(cur, 4),
                "holdout": round(cur_hold, 4), "outcome": "done", "phases": ["done"]})
    return current, log


def run_history(log: list[dict]) -> list[str]:
    """The recorded run history: every log entry's phases, in order."""
    return [ph for entry in log for ph in entry["phases"]]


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
    """Load bundled data plus any proposed cases and probes, and validate all of it."""
    seed = load("seed.json")
    if not isinstance(seed, dict) or "probes" not in seed:
        raise _bad("seed.json", "expected an object with 'probes'", "restore data/seed.json")
    b = {"pillars": load("pillars.json"), "links": load("links.json"), "seed": seed["probes"],
         "seed_version": str(seed.get("version", "")),
         "pool": load("pool.json") + load_extra(extra_probes, PROBE_KEYS),
         "cases": load("cases.json") + load_extra(extra_cases, CASE_KEYS)}
    validate(b)
    return b


def run(out: Path, extra_cases: list[str], extra_probes: list[str]) -> dict:
    """Validate on the train (dev) / test (holdout) split, fit on all cases, write results to ``out``."""
    b = bundle(extra_cases, extra_probes)
    pillars, links, start, pool, cases = b["pillars"], b["links"], b["seed"], b["pool"], b["cases"]
    train = [c for c in cases if c["split"] == "train"]
    test = [c for c in cases if c["split"] == "test"]

    base_all = evaluate(start, cases, links, pillars)
    fit_train, log_train = hillclimb(start, pool, train, links, pillars, holdout=test)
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
              "undetectable": undetectable, "pillars": pillars, "cases": cases, "pool": pool,
              "seed_ids": [p["id"] for p in start], "seed_version": b["seed_version"]}
    (out / "result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "framework.md").write_text(render_md(final, final_res, pillars), encoding="utf-8")

    vetoed = sum(1 for s in log_train if s.get("reason") == "holdout regressed")
    print(f"baseline (all cases): score {base_all['score']}  coverage {base_all['coverage']:.0%}")
    print(f"validation  train: {val['train']['coverage']:.0%}  held-out test: {val['test']['coverage']:.0%}"
          f"  (seed on test: {val['test_baseline']['coverage']:.0%}; holdout gate vetoed {vetoed} moves)")
    for cid, v in val["test"]["per_case"].items():
        if v["missed"]:
            print(f"   held-out miss {cid}: {v['missed']}")
    steps = sum(1 for s in log_final if s["outcome"] == "accepted")
    print(f"final (all cases): score {final_res['score']}  coverage {final_res['coverage']:.0%}"
          f"  probes {final_res['n_probes']}  steps {steps}")
    if undetectable:
        print(f"MECHANISMS NO POOL PROBE DETECTS (propose new probes): {undetectable}")
    print(f"wrote {out / 'result.json'} and {out / 'framework.md'}")
    return result


def vocab(extra_probes: list[str]) -> None:
    """Print every known mechanism tag and the probes that detect it."""
    b = bundle([], extra_probes)
    tags: dict[str, list[str]] = {}
    for c in b["cases"]:
        for m in c["mechanisms"]:
            tags.setdefault(m, [])
    for p in b["pool"]:
        if is_valid(p):
            for m in p["detects"]:
                tags.setdefault(m, []).append(p["id"])
    for m in sorted(tags):
        print(f"{m}: {', '.join(tags[m]) or '(no probe)'}")


def check_case(path: str, extra_probes: list[str]) -> None:
    """Report whether proposed cases break the current framework (fitted on bundled cases)."""
    b = bundle([], extra_probes)
    proposed = load_extra([path], CASE_KEYS)
    validate(dict(b, cases=b["cases"] + proposed))
    final, _ = hillclimb(b["seed"], b["pool"], b["cases"], b["links"], b["pillars"])
    known = detected(b["pool"])
    for c in proposed:
        r = evaluate(final, [c], b["links"], b["pillars"])["per_case"][c["id"]]
        new = [m for m in c["mechanisms"] if m not in known]
        verdict = "BREAKS the current framework" if r["missed"] else "is covered by the current framework"
        print(f"{c['id']}: coverage {r['coverage']:.0%}; {verdict}")
        if r["missed"]:
            print(f"   missed: {r['missed']}")
        if new:
            print(f"   no pool probe detects: {new} (propose a probe with --extra-probes)")


def parser() -> argparse.ArgumentParser:
    """The lab's argument parser; its epilog is ``COMMANDS``."""
    ap = argparse.ArgumentParser(prog="futurepath_lib.lab", description=__doc__.splitlines()[0],
                                 epilog="commands:\n  " + "\n  ".join(COMMANDS.values()),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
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
    return ap


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    a = parser().parse_args(argv)
    if a.cmd == "run":
        run(a.out, a.extra_cases, a.extra_probes)
    elif a.cmd == "vocab":
        vocab(a.extra_probes)
    else:
        check_case(a.path, a.extra_probes)


if __name__ == "__main__":
    main()
