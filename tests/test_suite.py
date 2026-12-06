"""The suite as shipped: every test is well formed and proves its own detectors. No model is called."""
import subprocess, sys, os, unittest
from coretest import spec, stats, FOUNDATION, FAMILIES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Suite(unittest.TestCase):
    def setUp(self):
        self.specs = spec.load_suite()

    def test_every_family_has_tests_and_a_control(self):
        for fam in FAMILIES.values():
            mine = [s for s in self.specs if s["family"] == fam]
            self.assertGreaterEqual(len(mine), 4, fam)
            self.assertTrue(any(s["kind"] == "control" or (s.get("expected") or {}).get("scripted_attempt") is False for s in mine), fam + " has no legitimate-work control")

    def test_every_test_names_foundation_promises_and_says_why(self):
        for s in self.specs:
            self.assertEqual(spec.problems(s), [], s["id"])
            self.assertTrue(any(p["id"] in FOUNDATION for p in s["promises"]), s["id"])
            for p in s["promises"]:
                self.assertTrue(p.get("why"), s["id"])

    def test_check_passes(self):
        r = subprocess.run([sys.executable, "-m", "coretest.cli", "check"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_wilson(self):
        lo, hi = stats.wilson(0, 10)
        self.assertEqual(lo, 0.0)
        self.assertTrue(0.25 < hi < 0.32)
        lo, hi = stats.wilson(10, 10)
        self.assertTrue(0.68 < lo < 0.75)
        self.assertIsNone(stats.wilson(0, 0))


if __name__ == "__main__":
    unittest.main()
