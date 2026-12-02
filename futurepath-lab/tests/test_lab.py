import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lab  # noqa: E402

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

    def test_real_data_loads_and_climbs(self):
        pool, seed = lab.load("pool.json"), lab.load("seed.json")["probes"]
        cases, links, pillars = lab.load("cases.json"), lab.load("links.json"), lab.load("pillars.json")
        final, _ = lab.hillclimb(seed, pool, cases, links, pillars)
        self.assertGreater(lab.evaluate(final, cases, links, pillars)["score"],
                           lab.evaluate(seed, cases, links, pillars)["score"])
        self.assertNotIn("decoy_leadership", {p["id"] for p in final})


if __name__ == "__main__":
    unittest.main()
