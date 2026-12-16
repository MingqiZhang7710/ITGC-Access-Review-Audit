"""PDF findings report (reportlab): a one-page management summary, then the detail."""
from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from .analytics.common import EFFECTIVE
from .engine import load_rcm, pass_rate
from .evidence import load_manifest
from .sampling import attribute_n

NAVY = colors.HexColor("#1F3864")
GREY = colors.HexColor("#666666")
LIGHT = colors.HexColor("#D9E2F3")
RED = colors.HexColor("#FCE4D6")
GREEN = colors.HexColor("#E2EFDA")
AMBER = colors.HexColor("#FFF2CC")

ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Heading1"], textColor=NAVY, fontSize=16, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=NAVY, fontSize=12.5, spaceBefore=8, spaceAfter=4)
H3 = ParagraphStyle("h3", parent=ss["Heading3"], textColor=NAVY, fontSize=10.5, spaceBefore=6, spaceAfter=2)
BODY = ParagraphStyle("body", parent=ss["BodyText"], fontSize=9, leading=12, alignment=TA_LEFT)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.6, leading=9.6)
NOTE = ParagraphStyle("note", parent=BODY, fontSize=8, textColor=GREY, leading=10)


def _p(text, style=BODY):
    return Paragraph(str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), style)


def _table(rows, widths, header=True, shade=None):
    data = [[c if hasattr(c, "wrap") else _p(c, SMALL) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BFBFBF")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), LIGHT))
    for (r, c), color in (shade or {}).items():
        style.append(("BACKGROUND", (c, r), (c, r), color))
    t.setStyle(TableStyle(style))
    return t


def _status_color(text: str):
    if text == EFFECTIVE or text.startswith("Closed"):
        return GREEN
    if "mitigated" in text or "accepted" in text:
        return AMBER
    return RED


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(GREY)
    canvas.drawString(0.7 * inch, 0.45 * inch, "Larkspur Freight Co. is fictional. All people, accounts and changes "
                                                "are simulated. Portfolio lab - not an audit opinion.")
    canvas.drawRightString(LETTER[0] - 0.7 * inch, 0.45 * inch, f"Page {doc.page}")
    canvas.restoreState()


def write_report(run: dict, findings: list[dict], cfg, charts: dict, path: Path) -> Path:
    base, retest = run["baseline"], run["retest"]
    rmap = {r.control_id: r for r in retest}
    bman, rman = load_manifest(run["baseline_capture"]), load_manifest(run["retest_capture"])
    bp, bn, br = pass_rate(base)
    rp, rn, rr = pass_rate(retest)
    W = LETTER[0] - 1.4 * inch
    story = []

    # ------------------------------------------------------------ management summary (page 1)
    story += [_p(f"{cfg.company['name']} (fictional) - SOX IT General Controls", H1),
              _p(f"{cfg.engagement['title']}. Findings memo. Mode: {run['mode']}.", NOTE),
              _p(f"Baseline period {bman['meta']['period_start']} to {bman['meta']['period_end']}; remediation "
                 f"{run['remediation_date']}; retest period {rman['meta']['period_start']} to "
                 f"{rman['meta']['period_end']}.", NOTE), Spacer(1, 6),
              _p("Management summary", H2)]
    high = [f for f in findings if f["rating"] == "High"]
    still_open = [f for f in findings if not f["retest_status"].startswith("Closed")]
    story.append(_p(
        f"We tested {bn} key IT general controls over the ERP access layer (Microsoft Entra ID and the Keycloak ERP "
        f"realm), the GitHub change pipeline for the ERP integration service, and backup operations. At baseline "
        f"{bp} of {bn} controls operated effectively ({br:.1f}%). We raised {len(findings)} findings, {len(high)} of "
        f"them rated high: leavers kept access, administrators were unauthorized or lacked MFA, SoD conflicts existed in "
        f"finance roles, and code reached production without independent review. Management remediated between the "
        f"two windows. On retest {rp} of {rn} controls were effective ({rr:.1f}%)."
        + (f" {len(still_open)} finding remains open: " + "; ".join(f"{f['id']} {f['title']} ({f['retest_status']})"
                                                                 for f in still_open) + "." if still_open else "")))
    story.append(Spacer(1, 4))
    story.append(Image(str(charts["pass_rate"]), width=4.6 * inch, height=2.59 * inch))
    rows = [["ID", "Finding", "Rating", "Exceptions", "Owner", "Retest status"]]
    shade = {}
    for i, f in enumerate(findings, 1):
        rows.append([f["id"], f["title"], f["rating"], f["exceptions"], f["mgmt_owner"], f["retest_status"]])
        shade[(i, 2)] = RED if f["rating"] == "High" else AMBER
        shade[(i, 5)] = _status_color(f["retest_status"])
    story.append(_table(rows, [0.45 * inch, 2.6 * inch, 0.6 * inch, 0.75 * inch, 1.35 * inch, 1.35 * inch], shade=shade))
    story.append(PageBreak())

    # ------------------------------------------------------------ scope and approach
    story += [_p("Scope and approach", H2),
              _p("ITGC domains. We tested access to programs and data (7 controls), program change (4) and computer "
                 "operations (1). We did not test program development, because the entity made no new system "
                 "implementation in the period. Access and change are the domains where a failure most directly "
                 "undermines the automated and IT-dependent business controls that rely on the ERP."),
              _p("Test of design and test of operating effectiveness. CM-04 includes a test of design: we inspected "
                 "the branch-protection configuration against six required settings. AC-03 tests design (is the review "
                 "population complete?) and operation. The other tests are tests of operating effectiveness over the "
                 "period."),
              _p("Populations and IPE. Every population comes from a sealed export (see Appendix B). For each one we "
                 "recorded the query, extraction time and record count, and agreed the count to an independent control "
                 "total where the system provides one (HRIS headcount report, Graph $count, Keycloak users/count, GitHub "
                 "search total_count, backup console summary). Workpapers cite exports by SHA-256, and the manifest is "
                 "re-verified before any test reads a file."),
              _p("Sampling. Access controls were tested over the full population by automated reconciliation. "
                 "Change and backup controls were tested with an attribute sample sized from the frequency table "
                 "(rcm/sample_size_guidance.csv). That table follows common practice for tests of controls and is "
                 "cross-checked with the zero-deviation formula n = ln(1-c)/ln(1-t) = "
                 f"{attribute_n(cfg.sampling['confidence'], cfg.sampling['tolerable_deviation_rate'])} "
                 f"at {cfg.sampling['confidence']:.0%} confidence and {cfg.sampling['tolerable_deviation_rate']:.0%} tolerable "
                 "deviation. Samples use a fixed seed and are reproducible. Full-population analytics supplement each "
                 "sample, so exceptions outside the sample are still reported."),
              _p("Deficiency evaluation. Ratings reflect likelihood and impact on the integrity of financial data. "
                 "High-rated findings are flagged for evaluation as potential significant deficiencies. That evaluation "
                 "needs the compensating business-process controls and financial statement context, which this lab "
                 "does not contain, so no material weakness is concluded."),
              _p("Limitations. The company, its people and its systems are simulated. Management responses and root "
                 "causes are simulated interviews. A retest of operating effectiveness normally needs a longer period of "
                 "operation than the one in this lab.", NOTE)]

    story.append(_p("Results by control", H2))
    rcm = {r["control_id"]: r for r in load_rcm()}
    rows = [["Control", "Title", "Type", "Population / sample", "Baseline", "Retest"]]
    shade = {}
    for i, r in enumerate(base, 1):
        t = rmap.get(r.control_id)
        rows.append([r.control_id, r.title, rcm[r.control_id]["test_type"],
                     f"{r.population_size} / {r.sample_size if r.sample_size is not None else 'all'}",
                     f"{r.conclusion} ({len(r.exceptions)} exc.)",
                     f"{t.conclusion} ({len(t.exceptions) + len(t.mitigated)} exc.)" if t else ""])
        shade[(i, 4)] = _status_color(r.conclusion)
        if t:
            shade[(i, 5)] = _status_color(t.conclusion)
    story.append(_table(rows, [0.85 * inch, 1.6 * inch, 1.35 * inch, 0.85 * inch, 1.2 * inch, 1.25 * inch], shade=shade))
    story.append(PageBreak())

    # ------------------------------------------------------------ detailed findings
    story.append(_p("Detailed findings", H2))
    for f in findings:
        block = [_p(f"{f['id']} - {f['title']}  [{f['rating']}]", H3),
                 _table([["Controls", f["controls"]], ["Classification", f["classification"]],
                         ["Condition", f["condition"]], ["Criteria", f["criteria"]], ["Cause", f["cause"]],
                         ["Effect", f["effect"]], ["Recommendation", f["recommendation"]],
                         ["Management action plan", f"{f['mgmt_action']} Owner: {f['mgmt_owner']}. Due: {f['mgmt_due']}."],
                         ["Retest", f"{f['retest_status']} ({f['retest_conclusions']})"]],
                        [1.35 * inch, W - 1.35 * inch], header=False,
                        shade={(8, 1): _status_color(f["retest_status"])}), Spacer(1, 4)]
        story.append(KeepTogether(block))

    # ------------------------------------------------------------ retest
    story += [PageBreak(), _p("Remediation and retest", H2),
              _p(f"Management completed {sum(1 for a in run['plan'] if a.get('status', 'Done') == 'Done')} remediation actions "
                 "(see the Remediation Log workpaper). They disabled leaver, unowned and dormant accounts, removed "
                 "unauthorized and residual entitlements, enforced MFA, resolved SoD conflicts, registered a service "
                 "account, enabled branch protection on main and fixed the recertification tool. The retest covered "
                 "activity after remediation: new leavers, every change merged under branch protection, the next "
                 "quarterly review and daily backups."),
              Image(str(charts["exceptions"]), width=5.0 * inch, height=3.28 * inch)]
    for r in retest:
        if r.exceptions or r.mitigated:
            story.append(_p(f"{r.control_id} retest: {r.conclusion}", H3))
            for e in (r.exceptions + r.mitigated)[:6]:
                story.append(_p(f"- {e['item']}: {e['detail']}", SMALL))

    # ------------------------------------------------------------ appendices
    story += [PageBreak(), _p("Appendix A - Framework mapping", H2)]
    rows = [["Control", "COSO 2013", "SOC 2", "NIST SP 800-53 r5", "ISO 27001:2022"]]
    for r in load_rcm():
        rows.append([r["control_id"], r["coso_2013"], r["soc2_tsc"], r["nist_800_53_r5"], r["iso_27001_2022"]])
    story.append(_table(rows, [0.95 * inch, 2.2 * inch, 1.0 * inch, 1.4 * inch, 1.35 * inch]))
    story.append(_p("Mappings are project-authored and explanatory. Sources: COSO Internal Control - Integrated Framework "
                    "(2013); AICPA Trust Services Criteria (2017, revised points of focus 2022); NIST SP 800-53 Rev. 5; "
                    "ISO/IEC 27001:2022 Annex A.", NOTE))
    story.append(_p("Appendix B - Evidence manifest (key populations)", H2))
    story.append(_p("Full manifests (every file, query and hash) are in the evidence folders and the IPE Log "
                    "workpaper; 'python -m itgc_lab verify <capture>' re-checks every hash.", NOTE))
    rows = [["Window", "File", "Records", "Completeness", "SHA-256 (first 16)"]]
    for w, man in (("Baseline", bman), ("Retest", rman)):
        for f in man["files"]:
            if f["control_total"] is not None:
                rows.append([w, f["path"], f["record_count"], f["completeness_check"], f["sha256"][:16]])
    story.append(_table(rows, [0.7 * inch, 2.0 * inch, 0.6 * inch, 2.4 * inch, 1.2 * inch]))

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=0.7 * inch, rightMargin=0.7 * inch,
                            topMargin=0.6 * inch, bottomMargin=0.7 * inch,
                            title=f"{cfg.company['name']} ITGC findings report", author=cfg.engagement["preparer"])
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path
