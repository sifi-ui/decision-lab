import json
import subprocess
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path

from futurepath_lib import lab

DOCKER = Path(lab.__file__).resolve().parent.parent

LINKS = ["a", "b"]
PILLARS = [{"id": "P1"}, {"id": "P2"}]
CASES = [{"id": "c1", "mechanisms": ["m1", "m2"]}]


def probe(pid, detects, type_="evidence", falsifier="", pillar="P1", link="a"):
    return {"id": pid, "pillar": pillar, "link": link, "type": type_, "detects": detects,
            "text": pid, "falsifier": falsifier}


class TestEvaluate(unittest.TestCase):
    def test_unfalsifiable_inference_detects_nothing(self):
        bad = probe("x", ["m1", "m2"], type_="inference", falsifier="")
        self.assertEqual(lab.evaluate([bad], CASES, LINKS, PILLARS)["coverage"], 0)

    def test_falsifiable_inference_counts(self):
        good = probe("x", ["m1"], type_="inference", falsifier="rival wins")
        self.assertEqual(lab.evaluate([good], CASES, LINKS, PILLARS)["coverage"], 0.5)

    def test_missed_mechanisms_reported(self):
        r = lab.evaluate([probe("x", ["m1"])], CASES, LINKS, PILLARS)
        self.assertEqual(r["per_case"]["c1"]["missed"], ["m2"])

    def test_parsimony_penalty(self):
        one = lab.evaluate([probe("x", ["m1", "m2"])], CASES, LINKS, PILLARS)["score"]
        two = lab.evaluate([probe("x", ["m1", "m2"]), probe("y", ["m1"])], CASES, LINKS, PILLARS)["score"]
        self.assertGreater(one, two)


class TestValidation(unittest.TestCase):
    def test_bundled_data_is_valid(self):
        lab.bundle([], [])

    def test_unknown_ids_do_not_inflate_score(self):
        ghost = probe("x", ["m1", "m2"], pillar="ghost", link="ghost")
        r = lab.evaluate([ghost], CASES, LINKS, PILLARS)
        self.assertEqual((r["links"], r["pillars"]), (0, 0))
        self.assertLessEqual(r["score"], 1.0)

    def test_empty_mechanisms_rejected(self):
        with self.assertRaisesRegex(ValueError, "Fix:"):
            lab.validate_cases([dict(NEW_CASE, mechanisms=[])], "cases")

    def test_unknown_split_rejected(self):
        with self.assertRaisesRegex(ValueError, "Fix:"):
            lab.validate_cases([dict(NEW_CASE, split="dev")], "cases")

    def test_score_never_negative(self):
        many = [probe(f"p{i}", [], type_="bogus") for i in range(500)]
        self.assertEqual(lab.evaluate(many, CASES, LINKS, PILLARS)["score"], 0.0)


class TestHillclimb(unittest.TestCase):
    def test_improves_and_rejects_decoys(self):
        pool = [probe("good", ["m1", "m2"], pillar="P2", link="b"),
                probe("decoy", ["m1", "m2"], type_="inference", falsifier=""),
                probe("empty", [])]
        start = [probe("seed", [])]
        s0 = lab.evaluate(start, CASES, LINKS, PILLARS)["score"]
        final, log = lab.hillclimb(start, pool, CASES, LINKS, PILLARS)
        ids = {p["id"] for p in final}
        self.assertIn("good", ids)
        self.assertNotIn("decoy", ids)
        self.assertNotIn("empty", ids)
        self.assertGreater(log[-1]["score"], s0)

    def test_holdout_gate_vetoes_regression(self):
        # Removing "keeper" helps dev (parsimony) but drops holdout coverage of m2.
        keeper = probe("keeper", ["m2"])
        dev_case = [{"id": "d", "mechanisms": ["m1"]}]
        holdout = [{"id": "h", "mechanisms": ["m2"]}]
        final, log = lab.hillclimb([keeper], [probe("good", ["m1"])], dev_case, LINKS, PILLARS, holdout=holdout)
        self.assertIn("keeper", {p["id"] for p in final})
        self.assertIn("holdout regressed", [s.get("reason") for s in log])
        ungated, _ = lab.hillclimb([keeper], [probe("good", ["m1"])], dev_case, LINKS, PILLARS)
        self.assertNotIn("keeper", {p["id"] for p in ungated})

    def test_history_follows_transitions(self):
        _, log = lab.hillclimb([], [probe("good", ["m1"])], CASES, LINKS, PILLARS)
        hist = lab.run_history(log)
        self.assertEqual(hist[0], "start")
        self.assertEqual(hist[-1], "done")
        self.assertTrue(set(pairwise(hist)) <= lab.TRANSITIONS)

    def test_shadowing_ids_rejected(self):
        with self.assertRaisesRegex(ValueError, "Fix:"):
            lab.hillclimb([probe("x", [])], [probe("x", ["m1"])], CASES, LINKS, PILLARS)

    def test_real_data_loads_and_climbs(self):
        pool, seed = lab.load("pool.json"), lab.load("seed.json")["probes"]
        cases, links, pillars = lab.load("cases.json"), lab.load("links.json"), lab.load("pillars.json")
        final, _ = lab.hillclimb(seed, pool, cases, links, pillars)
        self.assertGreater(lab.evaluate(final, cases, links, pillars)["score"],
                           lab.evaluate(seed, cases, links, pillars)["score"])
        self.assertNotIn("decoy_leadership", {p["id"] for p in final})


NEW_CASE = {"id": "probe_case", "split": "test", "kind": "illustrative", "source": "test",
            "summary": "s", "trap": "t", "mechanisms": ["brand_new_mechanism", "distribution"]}
NEW_PROBE = {"id": "new_probe", "pillar": "P4", "link": "outcomes", "type": "evidence",
             "detects": ["brand_new_mechanism"], "text": "q"}


class TestExtras(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "cases.json").write_text(json.dumps([NEW_CASE]))
        (self.tmp / "probes.json").write_text(json.dumps([NEW_PROBE]))

    def test_missing_keys_rejected(self):
        (self.tmp / "bad.json").write_text(json.dumps([{"id": "x"}]))
        with self.assertRaises(ValueError):
            lab.load_extra([str(self.tmp / "bad.json")], lab.CASE_KEYS)

    def test_duplicate_ids_rejected(self):
        (self.tmp / "dup.json").write_text(json.dumps([dict(NEW_CASE, id="china_pilots")]))
        with self.assertRaises(ValueError):
            lab.bundle([str(self.tmp / "dup.json")], [])

    def test_new_mechanism_flagged_then_covered_by_new_probe(self):
        r1 = lab.run(self.tmp / "a", [str(self.tmp / "cases.json")], [])
        self.assertIn("brand_new_mechanism", r1["undetectable"])
        r2 = lab.run(self.tmp / "b", [str(self.tmp / "cases.json")], [str(self.tmp / "probes.json")])
        self.assertEqual(r2["undetectable"], [])
        self.assertIn("new_probe", {p["id"] for p in r2["framework"]})

    def test_cli_and_render(self):
        env = {"PYTHONPATH": str(DOCKER), "PATH": "/usr/bin:/bin"}
        out = self.tmp / "cli"
        subprocess.run([sys.executable, "-m", "futurepath_lib.lab", "run", "--out", str(out)],
                       check=True, env=env, capture_output=True)
        subprocess.run([sys.executable, "-m", "futurepath_lib.render_html", str(out)],
                       check=True, env=env, capture_output=True)
        self.assertIn("FuturePath Lab", (out / "report.html").read_text())
        res = subprocess.run([sys.executable, "-m", "futurepath_lib.lab", "check-case",
                              str(self.tmp / "cases.json")], check=True, env=env, capture_output=True, text=True)
        self.assertIn("BREAKS", res.stdout)


if __name__ == "__main__":
    unittest.main()
