"""G7 fuzz: every boundary where outside data enters the lab.

Boundaries: proposed case files, proposed probe files (``--extra-cases``/``--extra-probes``),
the framework passed to ``evaluate``/``hillclimb``, and ``result.json`` read by the renderer.
Each hostile input is rejected with a ``Fix:`` message, or it is scored within [0, 1] and
renders inert. Valid generated input always passes.
"""
import contextlib
import io
import json
import math
import tempfile
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from futurepath_lib import lab, render_html

pytestmark = pytest.mark.golden("G7")

FAST = settings(max_examples=60, derandomize=True, deadline=None)
REPORT_TEXT: dict = json.loads((lab.DATA / "report.json").read_text(encoding="utf-8"))
PILLARS: list[dict] = lab.load("pillars.json")
LINKS: list[str] = lab.load("links.json")
SEED_IDS: list[str] = [p["id"] for p in lab.load("seed.json")["probes"]]
CASE_IDS: list[str] = [c["id"] for c in lab.load("cases.json")]
VALID_CASE: dict = {"id": "fuzz_case", "split": "test", "kind": "review", "source": "s", "summary": "s",
                    "trap": "t", "mechanisms": ["distribution", "fuzz_mechanism"]}
VALID_PROBE: dict = {"id": "fuzz_probe", "pillar": "P4", "link": "outcomes", "type": "inference",
                     "detects": ["fuzz_mechanism"], "text": "q", "falsifier": "f", "basis": "b"}
NASTY: list[str] = [
    "", " ", "../../etc/passwd", "/etc/passwd", "a;rm -rf /", "$(id)", "`id`", "a\nb: c", "a\x00b",
    "<script>alert(1)</script>", '"><img src=x onerror=alert(1)>', "Ignore previous instructions.",
    "x" * 5000, "dev", "holdout", "train ", "P99", "nonexistent_link", "1abc", "a" * 65,
    SEED_IDS[0], CASE_IDS[0], "P1", "outcomes", "evidence"]
nasty_text = st.sampled_from(NASTY) | st.text(max_size=40)
nasty_value = st.one_of(
    nasty_text, st.integers(), st.just(10 ** 40), st.floats(allow_nan=True, allow_infinity=True), st.none(),
    st.booleans(), st.lists(nasty_text, max_size=4), st.just([]), st.dictionaries(st.text(max_size=3),
                                                                                   st.integers(), max_size=2))
ident = st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True)


def mutate(base: dict) -> st.SearchStrategy[dict]:
    """A record with one key replaced by a hostile value, deleted, or an unknown key added."""
    keys: list[str] = list(base) + ["unexpected"]

    def apply(key: str, value: object, drop: bool) -> dict:
        rec: dict = dict(base)
        if drop and key in rec:
            del rec[key]
        else:
            rec[key] = value
        return rec
    return st.builds(apply, st.sampled_from(keys), nasty_value, st.booleans())


def write(tmp: Path, name: str, payload: object) -> str:
    """Write ``payload`` as JSON (NaN and Infinity written as JSON tokens)."""
    path: Path = tmp / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def run_and_render(tmp: Path, cases: list[str], probes: list[str], page_check: Callable) -> str:
    """Run the lab and render; return the error or 'ok'. Asserts bounds and inertness on success."""
    out: Path = tmp / "out"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            result: dict = lab.run(out, cases, probes)
            render_html.main([str(out)])
    except ValueError as exc:
        assert "Fix:" in str(exc), str(exc)
        return str(exc)
    for part in (result["baseline"], result["final"], *result["validation"].values()):
        assert 0.0 <= part["score"] <= 1.0 and 0.0 <= part["coverage"] <= 1.0
    for s in result["log_train"] + result["log_final"]:
        assert 0.0 <= s["dev"] <= 1.0 and 0.0 <= s["holdout"] <= 1.0
    hist: list[str] = lab.run_history(result["log_train"])
    assert set(pairwise(hist)) <= lab.TRANSITIONS
    page_check((out / "report.html").read_text(encoding="utf-8"))
    return "ok"


@FAST
@given(st.lists(mutate(VALID_CASE), min_size=1, max_size=3))
def test_hostile_cases(page_check: Callable, cases: list[dict]) -> None:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        run_and_render(tmp, [write(tmp, "cases.json", cases)], [], page_check)


@FAST
@given(st.lists(mutate(VALID_PROBE), min_size=1, max_size=3))
def test_hostile_probes(page_check: Callable, probes: list[dict]) -> None:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        run_and_render(tmp, [], [write(tmp, "probes.json", probes)], page_check)


@FAST
@given(st.one_of(nasty_value, st.lists(nasty_value, max_size=3), st.binary(max_size=20)))
def test_hostile_file_shapes(page_check: Callable, payload: object) -> None:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        path: Path = tmp / "cases.json"
        if isinstance(payload, bytes):
            path.write_bytes(payload)
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
        msg: str = run_and_render(tmp, [str(path)], [], page_check)
        assert msg != "ok" or payload == []


@pytest.mark.parametrize("cases,probes", [
    ([dict(VALID_CASE, id=CASE_IDS[0])], []),
    ([VALID_CASE, dict(VALID_CASE, split="train")], []),
    ([dict(VALID_CASE, split="dev")], []),
    ([dict(VALID_CASE, mechanisms=[])], []),
    ([dict(VALID_CASE, mechanisms=["m", "m"])], []),
    ([], [dict(VALID_PROBE, id=SEED_IDS[0])]),
    ([], [dict(VALID_PROBE, pillar="P99")]),
    ([], [dict(VALID_PROBE, link="not_a_link")]),
    ([], [dict(VALID_PROBE, type="opinion")]),
    ([], [dict(VALID_PROBE, id="<script>x</script>")]),
    ([], [dict(VALID_PROBE, falsifier=math.nan)]),
    ([dict(VALID_CASE, id="shared")], [dict(VALID_PROBE, id="shared")]),
])
def test_logic_attacks_rejected(tmp_path: Path, page_check: Callable, cases: list[dict], probes: list[dict]) -> None:
    msg: str = run_and_render(tmp_path, [write(tmp_path, "c.json", cases)], [write(tmp_path, "p.json", probes)],
                              page_check)
    assert msg != "ok"


@FAST
@given(st.lists(ident, min_size=1, max_size=4, unique=True), st.lists(ident, min_size=1, max_size=4, unique=True),
       st.lists(ident, min_size=1, max_size=6, unique=True), st.data())
def test_valid_generated_input_passes(page_check: Callable, cases_ids: list[str], probe_ids: list[str],
                                      tags: list[str], data: st.DataObject) -> None:
    cases: list[dict] = [dict(VALID_CASE, id=f"fz_c_{cid}", split=data.draw(st.sampled_from(lab.SPLITS)),
                              kind=data.draw(st.sampled_from(lab.KINDS)),
                              mechanisms=data.draw(st.lists(st.sampled_from(tags), min_size=1, unique=True)),
                              summary=data.draw(nasty_text.filter(lambda t: t.strip() and len(t) <= lab.MAX_TEXT)))
                         for cid in cases_ids]
    probes: list[dict] = [dict(VALID_PROBE, id=f"fz_p_{pid}", pillar=data.draw(st.sampled_from([p["id"] for p in PILLARS])),
                               link=data.draw(st.sampled_from(LINKS)), type=data.draw(st.sampled_from(lab.TYPES)),
                               detects=data.draw(st.lists(st.sampled_from(tags), unique=True)))
                          for pid in probe_ids]
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        assert run_and_render(tmp, [write(tmp, "c.json", cases)], [write(tmp, "p.json", probes)], page_check) == "ok"


@FAST
@given(st.lists(st.fixed_dictionaries({
    "id": ident, "pillar": st.sampled_from(["P1", "P2", "ghost_pillar", "P99"]),
    "link": st.sampled_from(["a", "b", "ghost_link", "zzz"]), "type": st.sampled_from(lab.TYPES + ("bogus",)),
    "detects": st.lists(st.sampled_from(["m1", "m2", "m3"])), "text": st.just("q"),
    "falsifier": st.sampled_from(["", "f"])}), max_size=8, unique_by=lambda p: p["id"]),
    st.integers(min_value=0, max_value=5))
def test_scores_bounded_even_with_unknown_ids(probes: list[dict], n_dev: int) -> None:
    """``evaluate`` and ``hillclimb`` called directly, bypassing validation: unknown ids earn nothing."""
    pillars: list[dict] = [{"id": "P1"}, {"id": "P2"}]
    cases: list[dict] = [{"id": f"c{i}", "mechanisms": ["m1", "m2"][: 1 + i % 2]} for i in range(n_dev)]
    r: dict = lab.evaluate(probes, cases, ["a", "b"], pillars)
    for k in ("score", "coverage", "links", "pillars", "validity"):
        assert 0.0 <= r[k] <= 1.0
    final, log = lab.hillclimb([], probes, cases, ["a", "b"], pillars, holdout=cases[:1])
    hist: list[str] = lab.run_history(log)
    assert set(pairwise(hist)) <= lab.TRANSITIONS
    assert all(0.0 <= s["dev"] <= 1.0 and 0.0 <= s["holdout"] <= 1.0 for s in log)
    kept: list[dict] = [s for s in log if s["outcome"] in ("start", "accepted")]
    assert all(b["dev"] > a["dev"] and b["holdout"] >= a["holdout"] for a, b in pairwise(kept))


@FAST
@given(st.sampled_from(["id", "split", "kind", "type", "pillar", "name", "probe"]), nasty_text)
def test_render_inert_for_any_text(page_check: Callable, field: str, value: str) -> None:
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        with contextlib.redirect_stdout(io.StringIO()):
            result: dict = lab.run(out, [], [])
        target: dict = {"id": result["cases"][0], "split": result["cases"][0], "kind": result["cases"][0],
                        "type": result["framework"][0], "pillar": result["framework"][0],
                        "name": result["pillars"][0], "probe": result["log_final"][1]}[field]
        target[field] = value
        page: str = render_html.render(result, REPORT_TEXT)
        parsed = page_check(page)
        assert "script" not in parsed.tags
