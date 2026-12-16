"""Change management (ITGC-CM-01 to CM-04): merged pull requests and commits on main."""
from __future__ import annotations

import re

from .. import sampling
from ..exports import P
from .common import Context, TestResult, mark, ts

REQUIRED = {
    "C1": ("Pull request required before merging", lambda p: bool(p.get("required_pull_request_reviews"))),
    "C2": ("At least one approving review required",
           lambda p: (p.get("required_pull_request_reviews") or {}).get("required_approving_review_count", 0) >= 1),
    "C3": ("Stale approvals dismissed when new commits are pushed",
           lambda p: bool((p.get("required_pull_request_reviews") or {}).get("dismiss_stale_reviews"))),
    "C4": ("Required status checks (CI) must pass",
           lambda p: bool((p.get("required_status_checks") or {}).get("contexts")
                          or (p.get("required_status_checks") or {}).get("checks"))),
    "C5": ("Rules also apply to administrators", lambda p: bool((p.get("enforce_admins") or {}).get("enabled"))),
    "C6": ("Force pushes blocked", lambda p: bool(p.get("required_pull_request_reviews"))
           and not (p.get("allow_force_pushes") or {}).get("enabled", False)),
}


def analyze(ctx: Context) -> dict:
    prefix = ctx.cfg.company["ticket_prefix"]
    key_re = re.compile(rf"\b{re.escape(prefix)}-\d+\b")
    tickets = {t["key"]: t for t in ctx.ev.json(P["tickets"])}
    start, end = ctx.change_period
    pulls = [p for p in ctx.ev.json(P["gh_pulls"]) if p.get("merged_at") and p["base"]["ref"] == "main"
             and start <= ts(p["merged_at"]) <= end]
    rows = []
    for p in sorted(pulls, key=lambda p: p["number"]):
        author = p["user"]["login"].lower()
        merged = ts(p["merged_at"])
        head = p["head"]["sha"]
        approvals = [r for r in p.get("reviews", []) if r["state"] == "APPROVED"
                     and r["user"]["login"].lower() != author and ts(r["submitted_at"]) <= merged]
        a1 = bool(approvals)
        a2 = any(r.get("commit_id") == head for r in approvals) if a1 else None
        runs = [c for c in p.get("check_runs", []) if c.get("head_sha") == head]
        a3 = bool(runs) and all(c.get("conclusion") == "success" for c in runs)
        keys = key_re.findall(f"{p['title']}\n{p.get('body') or ''}")
        ticket = next((tickets[k] for k in keys if k in tickets), None)
        a4 = ticket is not None
        a5 = (ticket["status"] == "Approved" and ticket.get("approved_at") and ts(ticket["approved_at"]) <= merged) \
            if ticket else None
        rows.append({"pr": p["number"], "title": p["title"][:70], "author": p["user"]["login"],
                     "merged_by": (p.get("merged_by") or {}).get("login"), "merged_at": p["merged_at"],
                     "approvers": ", ".join(sorted({r["user"]["login"] for r in approvals})) or "none",
                     "ci": ", ".join(f"{c['name']}={c.get('conclusion')}" for c in runs) or "no check runs",
                     "ticket": ticket["key"] if ticket else (", ".join(keys) or "none"),
                     "ticket_status": ticket["status"] if ticket else "n/a",
                     "A1": mark(a1), "A2": mark(a2), "A3": mark(a3), "A4": mark(a4), "A5": mark(a5),
                     "_ok": {"A1": a1, "A2": a2, "A3": a3, "A4": a4, "A5": a5}})
    decision = sampling.decide(len(rows), confidence=ctx.cfg.sampling["confidence"],
                               tolerable_rate=ctx.cfg.sampling["tolerable_deviation_rate"])
    label = f"change-{ctx.window}"
    sample = sampling.select(rows, decision.size, seed=ctx.seed, label=label, key=lambda r: r["pr"])
    return {"rows": rows, "sample": sample, "decision": decision,
            "seed_note": sampling.sample_seed_note(ctx.seed, label)}


def _result(ctx: Context, a: dict, control: str, wp: str, title: str, objective: str, attrs: list, procedures: list,
            explain) -> TestResult:
    codes = [c for c, _ in attrs]
    sample_pr = {r["pr"] for r in a["sample"]}
    exceptions = []
    for r in a["rows"]:
        for c in codes:
            if r["_ok"][c] is False:
                exceptions.append({"item": f"PR #{r['pr']}", "system": "GitHub", "attribute": c,
                                   "detail": explain(c, r), "in_sample": "Yes" if r["pr"] in sample_pr else
                                   "No (full-population analytics)",
                                   "severity": "High" if control == "ITGC-CM-01" else "Medium"})
    keep = ["pr", "title", "author", "merged_by", "merged_at", "approvers", "ci", "ticket", "ticket_status"]
    items = [{**{k: r[k] for k in keep}, **{c: r[c] for c in codes}} for r in a["sample"]]
    d = a["decision"]
    sampled_exc = [e for e in exceptions if e["in_sample"] == "Yes"]
    return TestResult(
        control_id=control, workpaper=wp, title=title,
        test_type="Test of operating effectiveness - attribute sample plus full-population analytics",
        objective=objective, procedures=procedures, attributes=attrs,
        population_desc=f"Pull requests merged into main between {ctx.change_period[0]:%Y-%m-%d %H:%M} and "
                        f"{ctx.change_period[1]:%Y-%m-%d %H:%M} UTC ({ctx.ev.meta.get('github_repo', '')})",
        population_size=len(a["rows"]), sample_size=d.size, sample_basis=d.basis, items=items,
        exceptions=exceptions, evidence=[P["gh_pulls"], P["tickets"]], sample_seed=a["seed_note"],
        metrics={"population": len(a["rows"]), "sample_size": d.size,
                 "sample_exceptions": len(sampled_exc), "population_exceptions": len(exceptions),
                 "prs_with_exception": len({e["item"] for e in exceptions})},
        ipe_notes=["The population count is agreed to the GitHub search API total_count for the same query "
                   "(see the IPE log)."],
    )


def test_cm(ctx: Context) -> list[TestResult]:
    a = analyze(ctx)
    common = ["Agreed the merged-PR export count to the GitHub search API total_count for the period.",
              f"Selected the sample with a fixed seed ({a['seed_note']})."]

    def explain(c: str, r: dict) -> str:
        return {
            "A1": f"No approving review by anyone other than the author ({r['author']}); merged by {r['merged_by']}"
                  + (" (self-merged)" if (r["merged_by"] or "").lower() == r["author"].lower() else ""),
            "A2": f"Approval by {r['approvers']} was given on an earlier commit; new commits were merged unreviewed",
            "A3": f"Merged with failing CI: {r['ci']}",
            "A4": f"No change ticket referenced or found (title: '{r['title']}')",
            "A5": f"Ticket {r['ticket']} was not approved before merge (status {r['ticket_status']})",
        }[c]

    return [
        _result(ctx, a, "ITGC-CM-01", "WP-CM-01", "Independent approval of changes",
                "Every production change is approved by someone other than its author before merge.",
                [("A1", "Approved by a person other than the author before merge"),
                 ("A2", "Approval covers the final (merged) head commit")],
                common + ["Inspected the PR reviews for an APPROVED state by a non-author, submitted before merged_at, "
                          "on the merged head SHA."], explain),
        _result(ctx, a, "ITGC-CM-02", "WP-CM-02", "Automated testing before merge",
                "Changes pass automated CI tests before merge.",
                [("A3", "All CI check runs on the merged head commit concluded 'success'")],
                common + ["Inspected the check runs for the merged head SHA."], explain),
        _result(ctx, a, "ITGC-CM-03", "WP-CM-03", "Change ticket authorization",
                "Every change links to a change ticket that was approved before the merge.",
                [("A4", "Change ticket referenced and found in the ticket export"),
                 ("A5", "Ticket status Approved, with an approval date before the merge")],
                common + ["Parsed the ticket key from the PR title or body and agreed it to the ticket export."], explain),
    ]


def test_cm04(ctx: Context) -> TestResult:
    prot = ctx.ev.json(P["gh_protection"])
    protected = "message" not in prot
    design = [{"check": c, "setting": desc, "result": mark(protected and fn(prot))} for c, (desc, fn) in REQUIRED.items()]
    start, end = ctx.change_period
    commits = [c for c in ctx.ev.json(P["gh_commits"]) if start <= ts(c["commit"]["committer"]["date"]) <= end]
    items, exceptions = [], []
    for c in commits:
        ok = bool(c.get("pulls"))
        items.append({"sha": c["sha"][:12], "date": c["commit"]["committer"]["date"],
                      "pushed_by": (c.get("author") or {}).get("login"), "message": c["commit"]["message"][:60],
                      "linked_pr": ", ".join(f"#{n}" for n in c.get("pulls", [])) or "none", "C7": mark(ok)})
        if not ok:
            exceptions.append({"item": c["sha"][:12], "system": "GitHub", "attribute": "C7",
                               "detail": f"Direct push to main by {(c.get('author') or {}).get('login')} on "
                                         f"{c['commit']['committer']['date']} with no pull request "
                                         f"('{c['commit']['message'][:50]}')", "severity": "High"})
    for d in design:
        if d["result"] != "✓":
            exceptions.append({"item": "main branch protection", "system": "GitHub", "attribute": d["check"],
                               "detail": f"Design gap: {d['setting']} is not enforced"
                                         + ("" if protected else " (branch is not protected)"),
                               "severity": "High"})
    return TestResult(
        control_id="ITGC-CM-04", workpaper="WP-CM-04", title="Restricted path to production (branch protection)",
        test_type="Test of design (configuration inspection) plus test of operating effectiveness (population)",
        objective="Direct changes to main are technically prevented.",
        procedures=["Inspected GET /repos/{repo}/branches/main/protection against the six required settings.",
                    "Examined every commit on main in the period for an associated merged pull request."],
        attributes=[(c, d) for c, (d, _) in REQUIRED.items()] + [("C7", "Commit on main traces to a merged PR")],
        population_desc="Branch protection configuration and all commits on main in the period",
        population_size=len(commits), sample_size=None, sample_basis="Full population (no sampling)",
        items=items, exceptions=exceptions, evidence=[P["gh_protection"], P["gh_commits"]],
        metrics={"commits_on_main": len(commits), "direct_pushes": sum(1 for e in exceptions if e["attribute"] == "C7"),
                 "design_gaps": sum(1 for e in exceptions if e["attribute"] != "C7"),
                 "branch_protected": protected, "design_checks": design},
    )
