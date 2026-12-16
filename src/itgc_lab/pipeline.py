"""End-to-end simulated audit: baseline test, remediation, retest, workpapers and report."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from .analytics.recert import generate_campaign, reviewer_packets, sign_off
from .config import LabConfig, iso
from .engine import run_tests
from .exports import hr_rows, write_simulated
from .remediation import apply_simulated, build_plan
from .scenario import build_retest_world, build_scenario


def run_simulated(cfg: LabConfig, out: Path, *, force: bool = False) -> dict:
    if out.exists() and any(out.iterdir()):
        if not force:
            raise FileExistsError(f"{out} is not empty (use --force to replace it)")
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    baseline = build_scenario(cfg)
    base_cap = write_simulated(baseline, out / "evidence" / "baseline", extracted_at=baseline.meta["as_of"])
    base_results = run_tests(cfg, base_cap)

    plan = build_plan(base_results)
    remediated = apply_simulated(baseline, plan, cfg.remediation_date)
    retest = build_retest_world(cfg, baseline, remediated)

    # The next quarterly review runs with the fixed tool on the state right after remediation.
    extract_at = datetime.combine(cfg.retest.start, time(6, 0), tzinfo=timezone.utc)
    owners = {(s["system"], s["account"]): s["owner_employee_id"] for s in remediated.reference["service_accounts"]}
    campaign = generate_campaign(remediated, extract_at=extract_at, signoff_days=cfg.thresholds["recert_signoff_days"],
                                 owner_of_service=owners)
    trail = sign_off(campaign, decisions={},
                     signed_at_for=lambda rid: extract_at + timedelta(days=3 + int(rid[1:]) % 8, hours=4))
    retest["recert"] = campaign
    ret_cap = write_simulated(retest, out / "evidence" / "retest", extracted_at=retest.meta["as_of"])
    ret_results = run_tests(cfg, ret_cap)

    recert_dir = out / "recertification"
    recert_dir.mkdir(exist_ok=True)
    packets = reviewer_packets(campaign, hr_rows(remediated))
    (recert_dir / "audit_trail.jsonl").write_text("".join(json.dumps(t) + "\n" for t in trail), encoding="utf-8")
    (recert_dir / "reviewer_packets.json").write_text(json.dumps(packets, indent=2), encoding="utf-8")
    (out / "remediation_log.json").write_text(json.dumps(remediated["remediation_log"], indent=2), encoding="utf-8")
    return {"baseline": base_results, "retest": ret_results, "plan": remediated["remediation_log"],
            "baseline_capture": base_cap, "retest_capture": ret_cap, "campaign": campaign, "trail": trail,
            "scenario": baseline, "mode": "simulated",
            "windows": {"baseline": cfg.baseline, "retest": cfg.retest}, "remediation_date": cfg.remediation_date,
            "generated_at": iso(cfg.retest.as_of)}
