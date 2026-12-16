"""Quarterly access recertification: test the campaign (ITGC-AC-03) and generate new campaigns."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from ..exports import P
from .access import KC, ENTRA, entitlements_by_account, load_hr, match_hr
from .common import Context, TestResult, mark, ts


def _key(system: str, account: str, entitlement: str) -> tuple[str, str, str]:
    """Entra accounts are compared by UPN prefix, because a live tenant uses its own domain."""
    acct = account.lower().split("@")[0] if system == "entra" else account.lower()
    return system, acct, entitlement


def test_ac03(ctx: Context) -> TestResult:
    rc = ctx.ev.json(P["recert"])
    camp = rc["campaign"]
    extract_at, due = ts(camp["extract_at"]), ts(camp["due_at"])
    items = rc["items"]
    hr_by_id, hr_by_email = load_hr(ctx)
    signoffs = {s["reviewer_employee_id"]: ts(s["signed_at"]) for s in rc["signoffs"]}
    actions = {a["item_id"]: a for a in rc["revocations"]}
    current = {_key("keycloak" if a["system"] == KC else "entra", a["account"], e)
               for a, e in entitlements_by_account(ctx)}
    revoke_days = ctx.t("recert_revoke_action_days")

    # R1: completeness. Every entitlement on an account that existed at extract time must be in the campaign.
    in_campaign = {_key(i["system"], i["account"], i["entitlement"]) for i in items}
    gaps = {}
    for a, e in entitlements_by_account(ctx):
        emp, _ = match_hr(a, hr_by_id, hr_by_email)
        if a["created"] and a["created"] > extract_at:
            continue
        if emp and emp["status"] == "Terminated" and emp["termination_date"] and \
                emp["termination_date"] <= extract_at.date().isoformat():
            continue  # leavers before the extract belong to WP-AC-01, not to the review population
        key = _key("keycloak" if a["system"] == KC else "entra", a["account"], e)
        if key not in in_campaign:
            gaps.setdefault((a["system"], a["account"]), []).append(e)

    exceptions, rows = [], []
    for (system, account), ents in sorted(gaps.items()):
        exceptions.append({"item": account, "system": system, "attribute": "R1",
                           "detail": f"Entitlements {', '.join(sorted(ents))} were never presented for review",
                           "severity": "Medium"})
    reviewers = sorted({i["reviewer_employee_id"] for i in items})
    for rid in reviewers:
        mine = [i for i in items if i["reviewer_employee_id"] == rid]
        pending = [i for i in mine if i["decision"] == "Pending"]
        signed = signoffs.get(rid)
        r2 = not pending and signed is not None
        r3 = (signed <= due) if signed else None
        revokes = [i for i in mine if i["decision"] == "Revoke"]
        not_done = []
        for i in revokes:
            act = actions.get(i["item_id"])
            still = _key(i["system"], i["account"], i["entitlement"]) in current
            on_time = act and ts(act["removed_at"]) <= ts(i["decided_at"]) + timedelta(days=revoke_days)
            if still or not on_time:
                not_done.append(i)
        r4 = (not not_done) if revokes else None
        emp = hr_by_id.get(rid, {})
        rows.append({"reviewer": f"{emp.get('display_name', rid)} ({emp.get('job_title', '')})", "employee_id": rid,
                     "items": len(mine), "pending": len(pending), "revokes": len(revokes),
                     "signed_at": signed.strftime("%Y-%m-%d") if signed else "not signed",
                     "R2": mark(r2), "R3": mark(r3), "R4": mark(r4)})
        if not r2:
            exceptions.append({"item": rid, "system": "Campaign", "attribute": "R2",
                               "detail": f"{emp.get('display_name', rid)} did not complete the review: "
                                         f"{len(pending)} of {len(mine)} items still pending", "severity": "Medium"})
        if r3 is False:
            exceptions.append({"item": rid, "system": "Campaign", "attribute": "R3",
                               "detail": f"Signed off {signed:%Y-%m-%d}, {(signed - due).days} days after the due date "
                                         f"{due:%Y-%m-%d}", "severity": "Low"})
        for i in not_done:
            exceptions.append({"item": f"{i['account']}:{i['entitlement']}", "system": i["system"], "attribute": "R4",
                               "detail": f"Revoke decided {i['decided_at'][:10]} but the entitlement is still assigned "
                                         f"at {ctx.as_of:%Y-%m-%d} and no removal is logged", "severity": "Medium"})
    return TestResult(
        control_id="ITGC-AC-03", workpaper="WP-AC-03", title="Quarterly user access recertification",
        test_type="Test of design and operating effectiveness - one quarterly instance",
        objective="Managers recertify user access each quarter, and revocations are carried out.",
        procedures=[f"Obtained campaign {camp['campaign_id']} (extract {camp['extract_at'][:10]}, due {camp['due_at'][:10]}).",
                    "Re-performed completeness: compared the campaign items with the entitlements in the current "
                    "Keycloak and Entra exports for accounts that existed at the extract date.",
                    "For every reviewer, checked completion and sign-off timeliness.",
                    f"For every revoke decision, checked for a removal within {revoke_days} days and that the "
                    "entitlement is gone from the current export."],
        attributes=[("R1", "Review population complete (all in-scope accounts and entitlements)"),
                    ("R2", "Reviewer completed every item and signed off"),
                    ("R3", f"Sign-off on or before the due date ({ctx.t('recert_signoff_days')} days)"),
                    ("R4", f"Revoke decisions actioned within {revoke_days} days")],
        population_desc=f"Quarterly control - 1 instance in the period ({camp['campaign_id']}); "
                        f"{len(reviewers)} reviewers, {len(items)} review items",
        population_size=1, sample_size=1,
        sample_basis="Quarterly control in a one-quarter period: the single instance is tested, and every "
                     "reviewer in it is examined",
        items=rows, exceptions=exceptions, evidence=[P["recert"], P["kc_roles"], P["entra_groups"], P["hr_roster"]],
        metrics={"reviewers": len(reviewers), "review_items": len(items), "population_gap_accounts": len(gaps),
                 "late_signoffs": sum(1 for e in exceptions if e["attribute"] == "R3"),
                 "incomplete_reviewers": sum(1 for e in exceptions if e["attribute"] == "R2"),
                 "revocations_not_actioned": sum(1 for e in exceptions if e["attribute"] == "R4")},
    )


# --------------------------------------------------------------------------- campaign generator

def generate_campaign(sc, *, extract_at, signoff_days: int, owner_of_service: dict) -> dict:
    """Create a recertification campaign from a scenario's current entitlements.

    Unlike the baseline campaign, accounts without an employee ID are routed to the owner in the
    service-account register (and unregistered ones to the CIO), so nothing drops out.
    """
    hr = {e["employee_id"]: e for e in sc.hr}
    cio = next(e for e in sc.hr if e["job_title"] == "Chief Information Officer")
    cfo = next(e for e in sc.hr if e["job_title"] == "Chief Financial Officer")
    items = []
    kc = {u["username"]: u for u in sc.keycloak["users"]}
    for username, roles in sorted(sc.keycloak["role_mappings"].items()):
        u = kc[username]
        if not u["enabled"]:
            continue
        emp_id = (u["attributes"].get("employee_id") or [None])[0]
        reviewer = (hr[emp_id]["manager_id"] or cfo["employee_id"]) if emp_id else owner_of_service.get(("keycloak", username), cio["employee_id"])
        for r in roles:
            items.append({"system": "keycloak", "account": username, "employee_id": emp_id, "entitlement": r,
                          "reviewer_employee_id": reviewer})
    entra = {u["id"]: u for u in sc.entra["users"]}
    for g, members in sorted(sc.entra["groups"].items()):
        for uid in members:
            u = entra[uid]
            if not u["accountEnabled"]:
                continue
            local = u["userPrincipalName"].split("@")[0]
            reviewer = (hr[u["employeeId"]]["manager_id"] or cfo["employee_id"]) if u["employeeId"] else \
                owner_of_service.get(("entra", local), cio["employee_id"])
            items.append({"system": "entra", "account": u["userPrincipalName"], "employee_id": u["employeeId"],
                          "entitlement": g, "reviewer_employee_id": reviewer})
    launched = extract_at + timedelta(days=1)
    due = launched + timedelta(days=signoff_days)
    q = (extract_at.month - 1) // 3 + 1
    return {"campaign": {"campaign_id": f"UAR-{extract_at:%Y}Q{q}", "extract_at": extract_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "launched_at": launched.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "due_at": due.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "scope": "Keycloak ERP realm roles; Entra ID privileged groups (incl. service accounts)",
                         "performed_by": "itgc_lab recert tool"},
            "items": [dict(i, item_id=f"UAR-{n:04d}", decision="Pending", decided_at=None)
                      for n, i in enumerate(items, 1)],
            "signoffs": [], "revocations": []}


def sign_off(campaign: dict, *, decisions: dict, signed_at_for) -> list[dict]:
    """Record each reviewer's decisions and sign-off. Returns a hash-chained audit trail."""
    trail, prev = [], "0" * 64
    for rid in sorted({i["reviewer_employee_id"] for i in campaign["items"]}):
        signed = signed_at_for(rid)
        for i in [i for i in campaign["items"] if i["reviewer_employee_id"] == rid]:
            i["decision"] = decisions.get((i["account"], i["entitlement"]), "Keep")
            i["decided_at"] = (signed - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            entry = {"item_id": i["item_id"], "reviewer": rid, "decision": i["decision"], "at": i["decided_at"], "prev": prev}
            prev = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()
            trail.append(dict(entry, hash=prev))
        campaign["signoffs"].append({"reviewer_employee_id": rid, "signed_at": signed.strftime("%Y-%m-%dT%H:%M:%SZ")})
    return trail


def reviewer_packets(campaign: dict, hr_rows: list[dict]) -> dict[str, list[dict]]:
    """Per-manager review lists, as they would be emailed to each reviewer."""
    hr = {r["employee_id"]: r for r in hr_rows}
    out: dict[str, list[dict]] = {}
    for i in campaign["items"]:
        rid = i["reviewer_employee_id"]
        user = hr.get(i["employee_id"] or "", {})
        out.setdefault(rid, []).append({"item_id": i["item_id"], "user": user.get("display_name", i["account"]),
                                        "department": user.get("department", ""), "system": i["system"],
                                        "account": i["account"], "entitlement": i["entitlement"],
                                        "decision": i["decision"], "decided_at": i["decided_at"]})
    return out


__all__ = ["test_ac03", "generate_campaign", "sign_off", "reviewer_packets", "ENTRA"]
