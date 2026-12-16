"""The analytics must find exactly what the scenario planted, and remediation must close it."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from itgc_lab import sampling  # noqa: E402
from itgc_lab.config import load_config  # noqa: E402
from itgc_lab.engine import pass_rate, run_tests  # noqa: E402
from itgc_lab.evidence import verify  # noqa: E402
from itgc_lab.exports import write_simulated  # noqa: E402
from itgc_lab.pipeline import run_simulated  # noqa: E402
from itgc_lab.scenario import build_scenario  # noqa: E402


def items(result, *attrs, system=None):
    return sorted({e["item"] for e in result.exceptions if e["attribute"] in attrs
                   and (system is None or e["system"] == system)})


class BaselineDetection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.sc = build_scenario(cls.cfg)
        cls.cap = write_simulated(cls.sc, cls.tmp / "baseline", extracted_at=cls.sc.meta["as_of"])
        cls.r = {r.control_id: r for r in run_tests(cls.cfg, cls.cap)}
        cls.p = cls.sc.planted

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_headcount_is_200_active(self):
        active = [e for e in self.sc.hr if e["status"] in ("Active", "Leave")]
        self.assertEqual(len(active), 200)

    def test_roster_is_fictional(self):
        self.assertTrue(all(e["email"].endswith("@larkspur-freight.example") for e in self.sc.hr))

    def test_ac01_terminated_enabled(self):
        r = self.r["ITGC-AC-01"]
        self.assertEqual(items(r, "A1"), sorted(self.p["entra_terminated_enabled"]))
        self.assertEqual(items(r, "A2"), sorted(self.p["keycloak_terminated_enabled"]))
        self.assertEqual(items(r, "A3"), sorted(self.p["entra_post_termination_signin"]))

    def test_ac02_orphans(self):
        r = self.r["ITGC-AC-02"]
        self.assertEqual(items(r, "B1"), sorted(self.p["entra_orphans"] + self.p["keycloak_orphans"]))

    def test_ac03_recert(self):
        r = self.r["ITGC-AC-03"]
        self.assertEqual(items(r, "R1"), sorted(self.p["recert_population_gaps"]))
        self.assertEqual(items(r, "R2"), sorted(self.p["recert_incomplete"]))
        self.assertEqual(items(r, "R3"), sorted(self.p["recert_late"]))
        self.assertEqual(items(r, "R4"), sorted(self.p["recert_not_actioned"]))

    def test_ac04_dormant(self):
        r = self.r["ITGC-AC-04"]
        self.assertEqual(items(r, "D1"), sorted(self.p["entra_dormant"] + self.p["keycloak_dormant"]))

    def test_ac05_privileged(self):
        r = self.r["ITGC-AC-05"]
        self.assertEqual(items(r, "P1"), sorted(self.p["entra_priv_unauthorized"] + self.p["keycloak_priv_unauthorized"]))
        self.assertEqual(items(r, "P2"), sorted(self.p["entra_priv_no_mfa"] + self.p["keycloak_priv_no_mfa"]))

    def test_ac06_transfer_residual(self):
        r = self.r["ITGC-AC-06"]
        found = sorted((e["item"], e["detail"].split("'")[1]) for e in r.exceptions)
        self.assertEqual(found, sorted(self.p["transfer_residual"]))
        self.assertEqual(items(r, "T2"), [])

    def test_ac07_sod(self):
        r = self.r["ITGC-AC-07"]
        found = sorted((e["item"], e["rule_id"]) for e in r.exceptions)
        self.assertEqual(found, sorted(self.p["sod_conflicts"]))

    def test_change_management(self):
        nums = lambda res, *a: sorted(int(i.split("#")[1]) for i in items(res, *a))  # noqa: E731
        self.assertEqual(nums(self.r["ITGC-CM-01"], "A1"), sorted(self.p["change_no_independent_approval"]))
        self.assertEqual(nums(self.r["ITGC-CM-01"], "A2"), sorted(self.p["change_stale_approval"]))
        self.assertEqual(nums(self.r["ITGC-CM-02"], "A3"), sorted(self.p["change_ci_failed"]))
        self.assertEqual(nums(self.r["ITGC-CM-03"], "A4"), sorted(self.p["change_missing_ticket"]))
        self.assertEqual(nums(self.r["ITGC-CM-03"], "A5"), sorted(self.p["change_ticket_not_approved"]))
        pushes = items(self.r["ITGC-CM-04"], "C7")
        self.assertEqual(pushes, sorted(s[:12] for s in self.p["change_direct_pushes"]))
        self.assertEqual(self.r["ITGC-CM-04"].metrics["design_gaps"], 6)

    def test_backup_control_effective(self):
        self.assertTrue(self.r["ITGC-OP-01"].passed)

    def test_tampering_is_detected(self):
        path = self.cap / "keycloak" / "users.json"
        original = path.read_bytes()
        try:
            path.write_bytes(original.replace(b'"enabled": true', b'"enabled": false', 1))
            self.assertIn("hash mismatch: keycloak/users.json", verify(self.cap))
            with self.assertRaises(ValueError):
                run_tests(self.cfg, self.cap)
        finally:
            path.write_bytes(original)
        self.assertEqual(verify(self.cap), [])

    def test_runs_are_reproducible(self):
        again = write_simulated(build_scenario(self.cfg), self.tmp / "again", extracted_at=self.sc.meta["as_of"])
        a = (self.cap / "manifest.json").read_text(encoding="utf-8")
        b = (again / "manifest.json").read_text(encoding="utf-8")
        self.assertEqual(a, b)


class Sampling(unittest.TestCase):
    def test_attribute_formula(self):
        self.assertEqual(sampling.attribute_n(0.90, 0.10), 22)
        self.assertEqual(sampling.attribute_n(0.95, 0.10), 29)

    def test_bands(self):
        self.assertEqual(sampling.decide(176).size, 25)
        self.assertEqual(sampling.decide(176, higher_risk=True).size, 60)
        self.assertEqual(sampling.decide(40).size, 20)
        self.assertEqual(sampling.decide(3).size, 2)
        self.assertEqual(sampling.decide(1).size, 1)
        self.assertEqual(sampling.decide(92, frequency="Daily").size, 20)

    def test_selection_reproducible(self):
        pop = list(range(500))
        a = sampling.select(pop, 25, seed=1, label="x")
        self.assertEqual(a, sampling.select(pop, 25, seed=1, label="x"))
        self.assertNotEqual(a, sampling.select(pop, 25, seed=1, label="y"))


class EndToEnd(unittest.TestCase):
    def test_remediation_and_retest(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            run = run_simulated(load_config(), tmp / "run")
            self.assertEqual(pass_rate(run["baseline"])[:2], (1, 12))
            self.assertEqual(pass_rate(run["retest"])[:2], (11, 12))
            rt = {r.control_id: r for r in run["retest"]}
            self.assertEqual(sum(len(r.exceptions) for r in run["retest"]), 0)
            self.assertEqual(len(rt["ITGC-AC-07"].mitigated), 1)
            self.assertEqual(rt["ITGC-AC-01"].population_size, 17)     # 3 new leavers handled on time
            self.assertTrue(rt["ITGC-CM-04"].metrics["branch_protected"])
            self.assertEqual(verify(run["retest_capture"]), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
