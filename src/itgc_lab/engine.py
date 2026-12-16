"""Run every control test against one sealed evidence capture."""
from __future__ import annotations

import csv
from pathlib import Path

from .analytics.access import test_ac01, test_ac02, test_ac04, test_ac05, test_ac06
from .analytics.change import test_cm, test_cm04
from .analytics.common import Context, TestResult
from .analytics.ops import test_op01
from .analytics.recert import test_ac03
from .analytics.sod import test_ac07
from .config import RCM_DIR, LabConfig
from .evidence import EvidenceReader

ORDER = ["ITGC-AC-01", "ITGC-AC-02", "ITGC-AC-03", "ITGC-AC-04", "ITGC-AC-05", "ITGC-AC-06", "ITGC-AC-07",
         "ITGC-CM-01", "ITGC-CM-02", "ITGC-CM-03", "ITGC-CM-04", "ITGC-OP-01"]


def load_rcm() -> list[dict]:
    with (RCM_DIR / "rcm.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def run_tests(cfg: LabConfig, capture: Path) -> list[TestResult]:
    ctx = Context(cfg, EvidenceReader(capture))
    results = [test_ac01(ctx), test_ac02(ctx), test_ac03(ctx), test_ac04(ctx), test_ac05(ctx), test_ac06(ctx),
               test_ac07(ctx), *test_cm(ctx), test_cm04(ctx), test_op01(ctx)]
    results.sort(key=lambda r: ORDER.index(r.control_id))
    return results


def pass_rate(results: list[TestResult]) -> tuple[int, int, float]:
    passed = sum(1 for r in results if r.passed)
    return passed, len(results), (100.0 * passed / len(results) if results else 0.0)


def summary_rows(results: list[TestResult]) -> list[dict]:
    rcm = {r["control_id"]: r for r in load_rcm()}
    return [{"control_id": r.control_id, "title": r.title, "domain": rcm[r.control_id]["itgc_domain"],
             "test_type": r.test_type, "population": r.population_size,
             "sample": r.sample_size if r.sample_size is not None else "Full population",
             "exceptions": len(r.exceptions), "mitigated": len(r.mitigated), "conclusion": r.conclusion}
            for r in results]
