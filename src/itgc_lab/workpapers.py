"""Excel audit workpapers (openpyxl)."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import sampling
from .analytics.common import EFFECTIVE, TestResult
from .engine import load_rcm, pass_rate
from .evidence import load_manifest
from .scenario import Scenario  # noqa: F401  (type hint only)

NAVY = "1F3864"
HEAD = PatternFill("solid", fgColor=NAVY)
SUB = PatternFill("solid", fgColor="D9E2F3")
OK_FILL = PatternFill("solid", fgColor="E2EFDA")
BAD_FILL = PatternFill("solid", fgColor="FCE4D6")
MIT_FILL = PatternFill("solid", fgColor="FFF2CC")
WHITE_B = Font(bold=True, color="FFFFFF")
BOLD = Font(bold=True)
TITLE = Font(bold=True, size=14, color=NAVY)
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")


def _safe(v):
    if isinstance(v, (list, tuple, set)):
        return ", ".join(map(str, v))
    if isinstance(v, dict):
        return str(v)
    return v


def _table(ws, row: int, headers: list[str], rows: list[list], widths: dict | None = None) -> int:
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=row, column=c, value=h)
        cell.fill, cell.font, cell.border, cell.alignment = HEAD, WHITE_B, BOX, WRAP
    for r_i, values in enumerate(rows, row + 1):
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r_i, column=c, value=_safe(v))
            cell.border, cell.alignment = BOX, WRAP
            if v == "✓":
                cell.fill, cell.alignment = OK_FILL, Alignment(horizontal="center", vertical="top")
            elif v == "X":
                cell.fill, cell.font = BAD_FILL, Font(bold=True, color="C00000")
                cell.alignment = Alignment(horizontal="center", vertical="top")
            elif v == "M":
                cell.fill, cell.alignment = MIT_FILL, Alignment(horizontal="center", vertical="top")
            elif isinstance(v, str) and v.startswith(("Not effective", "Open")) and ("mitigated" in v or "accepted" in v):
                cell.fill = MIT_FILL
            elif isinstance(v, str) and v.startswith(("Not effective", "Open")):
                cell.fill = BAD_FILL
            elif v in (EFFECTIVE, "Closed - retest passed"):
                cell.fill = OK_FILL
    return row + len(rows) + 2


def _kv(ws, row: int, pairs: list[tuple[str, str]]) -> int:
    for k, v in pairs:
        ws.cell(row=row, column=1, value=k).font = BOLD
        ws.cell(row=row, column=1).fill = SUB
        cell = ws.cell(row=row, column=2, value=_safe(v))
        cell.alignment = WRAP
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=8)
        row += 1
    return row + 1


def _widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _test_sheet(wb: Workbook, name: str, r: TestResult, manifest: dict, label: str, cfg) -> None:
    ws = wb.create_sheet(name)
    ws.sheet_properties.tabColor = "70AD47" if r.passed else ("FFC000" if r.mitigated and not r.exceptions else "C00000")
    ws["A1"] = f"{name} - {r.title} ({label})"
    ws["A1"].font = TITLE
    files = {f["path"]: f for f in manifest["files"]}
    ev_lines = [f"{p}  sha256:{files[p]['sha256'][:16]}...  ({files[p]['record_count']} records)" for p in r.evidence if p in files]
    row = _kv(ws, 3, [
        ("Control", f"{r.control_id}: {r.objective}"),
        ("Test type", r.test_type),
        ("Test window", f"{manifest['meta']['period_start']} to {manifest['meta']['period_end']}, "
                        f"as of {manifest['meta']['as_of']}"),
        ("Population", f"{r.population_desc}: {r.population_size}"),
        ("Sample", f"{r.sample_size if r.sample_size is not None else 'n/a'}. {r.sample_basis}"),
        ("Sample seed", r.sample_seed or "n/a"),
        ("Procedures", "\n".join(f"{i}. {p}" for i, p in enumerate(r.procedures, 1))),
        ("Attributes", "\n".join(f"{c}: {d}" for c, d in r.attributes)),
        ("Evidence (IPE)", "\n".join(ev_lines)),
        ("IPE notes", "\n".join(r.ipe_notes) or "Population completeness agreed per the IPE Log sheet"),
        ("Conclusion", r.conclusion),
        ("Prepared / reviewed", f"{cfg.engagement['preparer']} / {cfg.engagement['reviewer']}"),
    ])
    concl = ws.cell(row=row - 3, column=2)
    concl.font = Font(bold=True, color="375623" if r.passed else "C00000")
    for rr in range(3, row):
        ws.row_dimensions[rr].height = max(15, 15 * (str(ws.cell(row=rr, column=2).value or "").count("\n") + 1))
    design = r.metrics.get("design_checks")
    if design:
        ws.cell(row=row, column=1, value="Test of design: branch protection settings").font = BOLD
        row = _table(ws, row + 1, ["Check", "Required setting", "Result"],
                     [[d["check"], d["setting"], d["result"]] for d in design])
    ws.cell(row=row, column=1, value=f"Exceptions ({len(r.exceptions)})" + (
        f" and mitigated conflicts ({len(r.mitigated)})" if r.mitigated else "")).font = BOLD
    exc = r.exceptions + [dict(m, attribute=m["attribute"] + " (mitigated)") for m in r.mitigated]
    has_sample_col = any("in_sample" in e for e in exc)
    headers = ["#", "Item", "System", "Attribute", "Detail", "Severity"] + (["Found by"] if has_sample_col else [])
    rows = [[i, e["item"], e["system"], e["attribute"], e["detail"], e.get("severity", "")] +
            ([e.get("in_sample", "")] if has_sample_col else []) for i, e in enumerate(exc, 1)]
    row = _table(ws, row + 1, headers, rows or [["-", "No exceptions noted", "", "", "", ""]])
    ws.cell(row=row, column=1, value=f"Items tested ({len(r.items)})  -  tickmarks: ✓ attribute met, X exception, "
                                     "n/a not applicable, M mitigated").font = BOLD
    if r.items:
        keys = list(r.items[0].keys())
        _table(ws, row + 1, ["#"] + keys, [[i] + [it.get(k) for k in keys] for i, it in enumerate(r.items, 1)])
    _widths(ws, [16, 34, 18, 16, 60, 14, 22, 18, 14, 14, 10, 10, 10])
    ws.freeze_panes = "A3"


def write_workbook(run: dict, findings: list[dict], cfg, path: Path) -> Path:
    base, retest = run["baseline"], run["retest"]
    bman = load_manifest(run["baseline_capture"])
    rman = load_manifest(run["retest_capture"])
    wb = Workbook()

    # ---------------------------------------------------------------- Index
    ws = wb.active
    ws.title = "Index"
    ws["A1"] = f"{cfg.engagement['title']} - {cfg.company['name']} (fictional)"
    ws["A1"].font = TITLE
    bp, bn, br = pass_rate(base)
    rp, rn, rr = pass_rate(retest)
    row = _kv(ws, 3, [
        ("Entity", f"{cfg.company['name']} - fictional 200-employee freight company; all people are Faker-generated"),
        ("Mode", run["mode"]),
        ("Baseline window", f"{bman['meta']['period_start']} to {bman['meta']['period_end']} (as of {bman['meta']['as_of']})"),
        ("Remediation date", str(run["remediation_date"])),
        ("Retest window", f"{rman['meta']['period_start']} to {rman['meta']['period_end']} (as of {rman['meta']['as_of']})"),
        ("Systems in scope", "HRIS roster; Microsoft Entra ID; Keycloak realm larkspur-erp (ERP); GitHub repository "
                             f"{bman['meta'].get('github_repo', '')}; backup service"),
        ("Controls tested", f"{bn} key ITGCs (access to programs and data, program change, computer operations)"),
        ("Result", f"Baseline {bp}/{bn} effective ({br:.1f}%); after remediation {rp}/{rn} effective ({rr:.1f}%)"),
        ("Findings", f"{len(findings)} ({sum(f['rating'] == 'High' for f in findings)} high, "
                     f"{sum(f['rating'] == 'Medium' for f in findings)} medium)"),
        ("Prepared by", cfg.engagement["preparer"]),
        ("Reviewed by", cfg.engagement["reviewer"]),
    ])
    ws.cell(row=row, column=1, value="Workpaper index").font = BOLD
    rmap = {r.control_id: r for r in retest}
    rows = [["Summary", "Results summary and pass rates"], ["Dashboard", "Exception and risk charts"],
            ["RCM", "Risk and control matrix with framework mapping"], ["SoD Rules", "Conflict rule set"],
            ["Sampling", "Sample size methodology and decisions"], ["IPE Log", "Population completeness and hashes"]]
    rows += [[r.workpaper, f"{r.control_id} {r.title} - baseline: {r.conclusion}"] for r in base]
    rows += [["Findings", "Findings (CCCER), ratings and management action plans"],
             ["Remediation Log", "Actions taken between baseline and retest"]]
    rows += [["RT-" + r.workpaper[3:], f"{r.control_id} retest: {r.conclusion}"] for r in retest]
    _table(ws, row + 1, ["Sheet", "Content"], rows)
    _widths(ws, [22, 90, 10, 10, 10, 10, 10, 10])

    # ---------------------------------------------------------------- Summary
    ws = wb.create_sheet("Summary")
    ws["A1"] = "Results summary"
    ws["A1"].font = TITLE
    rcm = {r["control_id"]: r for r in load_rcm()}
    rows = []
    for r in base:
        t = rmap.get(r.control_id)
        rows.append([r.control_id, r.title, rcm[r.control_id]["itgc_domain"], r.population_size,
                     r.sample_size if r.sample_size is not None else "Full population", len(r.exceptions), r.conclusion,
                     (len(t.exceptions) + len(t.mitigated)) if t else "", t.conclusion if t else ""])
    row = _table(ws, 3, ["Control", "Title", "ITGC domain", "Population", "Sample", "Baseline exceptions",
                         "Baseline conclusion", "Retest exceptions", "Retest conclusion"], rows)
    _table(ws, row, ["Measure", "Baseline", "Retest"],
           [["Controls effective", f"{bp}/{bn}", f"{rp}/{rn}"], ["Pass rate", f"{br:.1f}%", f"{rr:.1f}%"],
            ["Total exceptions", sum(len(r.exceptions) for r in base), sum(len(r.exceptions) for r in retest)]])
    _widths(ws, [14, 40, 26, 12, 16, 12, 30, 12, 30])
    ws.freeze_panes = "A4"

    # ---------------------------------------------------------------- Dashboard
    ws = wb.create_sheet("Dashboard")
    ws["A1"] = "Dashboard"
    ws["A1"].font = TITLE
    ws.append([])
    ws.append(["Control", "Baseline exceptions", "Retest exceptions"])
    for r in base:
        t = rmap[r.control_id]
        ws.append([r.control_id.replace("ITGC-", ""), len(r.exceptions), len(t.exceptions) + len(t.mitigated)])
    end = ws.max_row
    ch = BarChart()
    ch.type, ch.style, ch.title = "bar", 10, "Exceptions by control"
    ch.add_data(Reference(ws, min_col=2, min_row=3, max_col=3, max_row=end), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=end))
    ch.height, ch.width = 9, 16
    ws.add_chart(ch, "E3")
    start = end + 2
    ws.cell(row=start, column=1, value="Rating")
    ws.cell(row=start, column=2, value="Findings")
    for i, rating in enumerate(("High", "Medium", "Low"), 1):
        ws.cell(row=start + i, column=1, value=rating)
        ws.cell(row=start + i, column=2, value=sum(f["rating"] == rating for f in findings))
    pie = PieChart()
    pie.title = "Findings by risk rating"
    pie.add_data(Reference(ws, min_col=2, min_row=start, max_row=start + 3), titles_from_data=True)
    pie.set_categories(Reference(ws, min_col=1, min_row=start + 1, max_row=start + 3))
    pie.dataLabels = DataLabelList()
    pie.dataLabels.showVal = True
    ws.add_chart(pie, "E22")
    s2 = start + 5
    ws.cell(row=s2, column=1, value="Window")
    ws.cell(row=s2, column=2, value="Pass rate %")
    ws.cell(row=s2 + 1, column=1, value="Baseline")
    ws.cell(row=s2 + 1, column=2, value=round(br, 1))
    ws.cell(row=s2 + 2, column=1, value="Retest")
    ws.cell(row=s2 + 2, column=2, value=round(rr, 1))
    pr = BarChart()
    pr.title, pr.style = "Control pass rate (%)", 10
    pr.add_data(Reference(ws, min_col=2, min_row=s2, max_row=s2 + 2), titles_from_data=True)
    pr.set_categories(Reference(ws, min_col=1, min_row=s2 + 1, max_row=s2 + 2))
    pr.dataLabels = DataLabelList()
    pr.dataLabels.showVal = True
    pr.y_axis.scaling.min, pr.y_axis.scaling.max = 0, 100
    ws.add_chart(pr, "N3")
    _widths(ws, [14, 18, 18])

    # ---------------------------------------------------------------- RCM, SoD rules
    ws = wb.create_sheet("RCM")
    ws["A1"] = "Risk and control matrix"
    ws["A1"].font = TITLE
    rcm_rows = load_rcm()
    cols = list(rcm_rows[0].keys())
    _table(ws, 3, cols, [[r[c] for c in cols] for r in rcm_rows])
    _widths(ws, [12, 18, 16, 9, 38, 30, 48, 18, 11, 14, 8, 20, 22, 18, 48, 10, 22, 18, 12, 16, 14])
    ws.freeze_panes = "B4"
    from .analytics.sod import load_rules
    ws = wb.create_sheet("SoD Rules")
    ws["A1"] = "Segregation-of-duties rule set"
    ws["A1"].font = TITLE
    _table(ws, 3, ["Rule", "Risk", "Scope", "Role A", "Role B", "Conflict"],
           [[r["rule_id"], r["risk_rating"], r["system_scope"], r["role_a"], r["role_b"], r["conflict_description"]]
            for r in load_rules()])
    _widths(ws, [10, 8, 10, 22, 40, 70])

    # ---------------------------------------------------------------- Sampling
    ws = wb.create_sheet("Sampling")
    ws["A1"] = "Sampling methodology"
    ws["A1"].font = TITLE
    g = sampling.guidance()
    row = _table(ws, 3, ["Frequency", "Max occurrences per quarter", "Sample (lower risk)", "Sample (higher risk)"],
                 [[r["frequency"], r["max_occurrences_per_quarter"], r["sample_size_lower_risk"],
                   r["sample_size_higher_risk"]] for r in g])
    n = sampling.attribute_n(cfg.sampling["confidence"], cfg.sampling["tolerable_deviation_rate"])
    row = _kv(ws, row, [("Statistical cross-check",
                         f"Zero expected deviations, {cfg.sampling['confidence']:.0%} confidence, "
                         f"{cfg.sampling['tolerable_deviation_rate']:.0%} tolerable deviation rate: n = ln(1-c)/ln(1-t) = {n}"),
                        ("Exceptions in a sample", "Any sampled exception is evaluated. If it is not an isolated, "
                         "explained deviation the control is concluded not effective (no sample extension in this lab). "
                         "Automated analytics over the full population supplement every sample."),
                        ("Reproducibility", "Each sample uses random.Random seeded from sha256('<lab seed>:<test label>'), "
                         "so re-running the lab reselects the same items.")])
    _table(ws, row, ["Window", "Control", "Population", "Sample", "Basis", "Seed"],
           [[w, r.control_id, r.population_size, r.sample_size if r.sample_size is not None else "Full population",
             r.sample_basis, r.sample_seed] for w, res in (("Baseline", base), ("Retest", retest)) for r in res])
    _widths(ws, [16, 16, 14, 14, 70, 60])

    # ---------------------------------------------------------------- IPE log
    ws = wb.create_sheet("IPE Log")
    ws["A1"] = "Information produced by the entity (IPE): completeness and accuracy log"
    ws["A1"].font = TITLE
    rows = []
    for w, man in (("Baseline", bman), ("Retest", rman)):
        for f in man["files"]:
            rows.append([w, f["path"], f["source_system"], f["query"], f["extracted_at"], f["record_count"],
                         f["control_total"] if f["control_total"] is not None else "", f["completeness_check"],
                         f["sha256"], f.get("notes", "")])
    _table(ws, 3, ["Window", "File", "Source", "Query / report", "Extracted at", "Records", "Control total",
                   "Completeness check", "SHA-256", "Notes"], rows)
    _widths(ws, [10, 36, 26, 60, 22, 9, 10, 50, 66, 40])
    ws.freeze_panes = "C4"

    # ---------------------------------------------------------------- test sheets
    for r in base:
        _test_sheet(wb, r.workpaper, r, bman, "baseline", cfg)

    # ---------------------------------------------------------------- findings
    ws = wb.create_sheet("Findings")
    ws["A1"] = "Findings and management action plans"
    ws["A1"].font = TITLE
    cols = ["id", "controls", "title", "rating", "classification", "condition", "criteria", "cause", "effect",
            "recommendation", "mgmt_owner", "mgmt_action", "mgmt_due", "exceptions", "retest_status"]
    _table(ws, 3, ["ID", "Controls", "Title", "Rating", "Deficiency classification", "Condition", "Criteria", "Cause",
                   "Effect", "Recommendation", "Owner", "Management action", "Due", "Exceptions", "Retest status"],
           [[f[c] for c in cols] for f in findings])
    _widths(ws, [7, 16, 28, 8, 26, 55, 40, 40, 40, 45, 20, 40, 11, 10, 24])
    ws.freeze_panes = "D4"

    ws = wb.create_sheet("Remediation Log")
    ws["A1"] = "Remediation actions (between baseline and retest)"
    ws["A1"].font = TITLE
    _table(ws, 3, ["#", "Control", "System", "Action", "Target", "Entitlement / rule", "Detail", "Status", "Applied"],
           [[i, a["control"], a["system"], a["action"], a["target"], a.get("entitlement") or a.get("rule_id") or "",
             a["detail"], a.get("status", ""), a.get("applied_on", a.get("applied_at", ""))]
            for i, a in enumerate(run["plan"], 1)])
    _widths(ws, [5, 13, 10, 24, 40, 22, 60, 12, 22])

    for r in retest:
        _test_sheet(wb, "RT-" + r.workpaper[3:], r, rman, "retest", cfg)

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def write_recert_workbook(campaign: dict, trail: list[dict], hr_rows: list[dict], path: Path) -> Path:
    """One sheet per reviewer (the packet each manager signs) plus the hash-chained audit trail."""
    from .analytics.recert import reviewer_packets
    packets = reviewer_packets(campaign, hr_rows)
    hr = {r["employee_id"]: r for r in hr_rows}
    signed = {s["reviewer_employee_id"]: s["signed_at"] for s in campaign["signoffs"]}
    wb = Workbook()
    ws = wb.active
    ws.title = "Campaign"
    ws["A1"] = f"Access recertification {campaign['campaign']['campaign_id']}"
    ws["A1"].font = TITLE
    row = _kv(ws, 3, [(k, v) for k, v in campaign["campaign"].items()])
    _table(ws, row, ["Reviewer", "Name", "Items", "Revokes", "Signed at"],
           [[rid, hr.get(rid, {}).get("display_name", rid), len(items), sum(i["decision"] == "Revoke" for i in items),
             signed.get(rid, "not signed")] for rid, items in sorted(packets.items())])
    _widths(ws, [16, 30, 10, 10, 24, 10, 10, 10])
    for rid, items in sorted(packets.items()):
        s = wb.create_sheet(rid)
        s["A1"] = f"Review packet - {hr.get(rid, {}).get('display_name', rid)} ({hr.get(rid, {}).get('job_title', '')})"
        s["A1"].font = TITLE
        keys = list(items[0].keys())
        _table(s, 3, keys, [[i[k] for k in keys] for i in items])
        _widths(s, [12, 24, 22, 10, 36, 22, 10, 22])
    t = wb.create_sheet("Audit Trail")
    t["A1"] = "Hash-chained sign-off log (each entry hashes the previous one)"
    t["A1"].font = TITLE
    if trail:
        keys = list(trail[0].keys())
        _table(t, 3, keys, [[e[k] for k in keys] for e in trail])
    _widths(t, [12, 12, 10, 22, 66, 66])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
