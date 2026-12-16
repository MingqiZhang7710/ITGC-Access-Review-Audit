"""Build the deliverables (workbook, PDF, charts, results.json) from a completed run."""
from __future__ import annotations

import json
from pathlib import Path

from .charts import exceptions_chart, pass_rate_chart
from .engine import pass_rate, summary_rows
from .exports import P
from .evidence import EvidenceReader
from .findings import build_findings
from .report import write_report
from .workpapers import write_recert_workbook, write_workbook


def build_deliverables(run: dict, cfg, out: Path) -> dict:
    findings = build_findings(run["baseline"], run["retest"], run["remediation_date"])
    bp, bn, br = pass_rate(run["baseline"])
    rp, rn, rr = pass_rate(run["retest"])
    charts = {
        "pass_rate": pass_rate_chart(run["baseline"], run["retest"], out / "pass-rate.png",
                                     subtitle=f"{cfg.company['name']} (fictional), {run['mode']} run: "
                                              f"{bn} key ITGCs, baseline vs retest"),
        "exceptions": exceptions_chart(run["baseline"], run["retest"], out / "exceptions-by-control.png"),
    }
    wb = write_workbook(run, findings, cfg, out / "ITGC-workpapers.xlsx")
    hr = EvidenceReader(run["retest_capture"]).csv(P["hr_roster"])
    rc = write_recert_workbook(run["campaign"], run["trail"], hr, out / "recertification" / "access-recertification.xlsx")
    pdf = write_report(run, findings, cfg, charts, out / "ITGC-findings-report.pdf")
    metrics = {r.control_id: {k: v for k, v in r.metrics.items() if k != "design_checks"} for r in run["baseline"]}
    results = {
        "mode": run["mode"],
        "baseline": {"passed": bp, "tested": bn, "pass_rate": round(br, 1), "controls": summary_rows(run["baseline"])},
        "retest": {"passed": rp, "tested": rn, "pass_rate": round(rr, 1), "controls": summary_rows(run["retest"])},
        "baseline_metrics": metrics,
        "retest_metrics": {r.control_id: {k: v for k, v in r.metrics.items() if k != "design_checks"} for r in run["retest"]},
        "findings": [{k: f[k] for k in ("id", "title", "rating", "exceptions", "retest_status")} for f in findings],
        "remediation_actions": len(run["plan"]),
    }
    (out / "results.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    return {"findings": findings, "workbook": wb, "recert_workbook": rc, "report": pdf, "charts": charts,
            "results": results}
