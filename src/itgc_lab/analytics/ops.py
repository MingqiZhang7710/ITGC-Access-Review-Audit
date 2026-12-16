"""Computer operations: daily backup monitoring (ITGC-OP-01)."""
from __future__ import annotations

from datetime import date, timedelta

from .. import sampling
from ..exports import P
from .common import Context, TestResult, mark, ts


def test_op01(ctx: Context) -> TestResult:
    hours = ctx.t("backup_rerun_hours")
    jobs = ctx.ev.csv(P["backup_jobs"])
    reviews = {r["date"]: r for r in ctx.ev.csv(P["backup_reviews"])}
    start, end = ctx.period
    days = []
    d = start.date()
    while d <= end.date():
        days.append(d.isoformat())
        d += timedelta(days=1)
    rows = []
    for day in days:
        todays = [j for j in jobs if j["scheduled_for"] == day and not j["rerun_of"]]
        failed = [j for j in todays if j["status"] != "Success"]
        rerun_ok, ticket_ok = True, True
        notes = []
        for f in failed:
            reruns = [j for j in jobs if j["rerun_of"] == f["job_id"] and j["status"] == "Success"
                      and ts(j["ended_at"]) - ts(f["ended_at"]) <= timedelta(hours=hours)]
            rerun_ok &= bool(reruns)
            ticket_ok &= bool(f["ticket"])
            notes.append(f"{f['job_id']} failed; rerun {'OK' if reruns else 'MISSING'}; ticket {f['ticket'] or 'none'}")
        rv = reviews.get(day)
        reviewed = bool(rv) and ts(rv["reviewed_at"]).date() <= date.fromisoformat(day) + timedelta(days=1)
        rows.append({"date": day, "jobs": len(todays), "failed": len(failed),
                     "reviewer": rv["reviewer_employee_id"] if rv else "none",
                     "reviewed_at": rv["reviewed_at"] if rv else "none", "notes": "; ".join(notes) or "all succeeded",
                     "B1": mark(reviewed), "B2": mark(rerun_ok if failed else None),
                     "B3": mark(ticket_ok if failed else None),
                     "_ok": {"B1": reviewed, "B2": rerun_ok if failed else None, "B3": ticket_ok if failed else None}})
    decision = sampling.decide(len(rows), frequency="Daily", confidence=ctx.cfg.sampling["confidence"],
                               tolerable_rate=ctx.cfg.sampling["tolerable_deviation_rate"])
    label = f"backup-{ctx.window}"
    # Days with failures are the riskier items; the sample is random but the analytics cover all days.
    sample = sampling.select(rows, decision.size, seed=ctx.seed, label=label, key=lambda r: r["date"])
    in_sample = {r["date"] for r in sample}
    exceptions = []
    for r in rows:
        for c, desc in (("B1", "Daily backup report not reviewed by the next day"),
                        ("B2", f"Failed job not rerun successfully within {hours} hours"),
                        ("B3", "Failed job has no incident ticket")):
            if r["_ok"][c] is False:
                exceptions.append({"item": r["date"], "system": "Backup", "attribute": c, "detail": f"{desc}: {r['notes']}",
                                   "in_sample": "Yes" if r["date"] in in_sample else "No (full-population analytics)",
                                   "severity": "Medium"})
    items = [{k: v for k, v in r.items() if k != "_ok"} for r in sample]
    return TestResult(
        control_id="ITGC-OP-01", workpaper="WP-OP-01", title="Backup monitoring and failure resolution",
        test_type="Test of operating effectiveness - attribute sample plus full-population analytics",
        objective=f"Daily backups complete, and failures are resolved within {hours} hours.",
        procedures=["Agreed the job-history export count to the backup console summary.",
                    f"Selected {decision.size} days at random with a fixed seed "
                    f"({sampling.sample_seed_note(ctx.seed, label)}).",
                    "For each sampled day, inspected the review sign-off and, for every failed job, the rerun and the ticket.",
                    "Re-performed the same checks over every day in the period."],
        attributes=[("B1", "Daily report reviewed by the next day"),
                    ("B2", f"Failed jobs rerun successfully within {hours} hours"),
                    ("B3", "Failed jobs have an incident ticket")],
        population_desc="Calendar days in the period (3 scheduled jobs per day)", population_size=len(rows),
        sample_size=decision.size, sample_basis=decision.basis, items=items, exceptions=exceptions,
        evidence=[P["backup_jobs"], P["backup_reviews"]], sample_seed=sampling.sample_seed_note(ctx.seed, label),
        metrics={"days": len(rows), "jobs": sum(r["jobs"] for r in rows), "failed_jobs": sum(r["failed"] for r in rows),
                 "sample_size": decision.size, "population_exceptions": len(exceptions)},
    )
