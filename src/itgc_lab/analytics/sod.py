"""Segregation of duties across the ERP and GitHub (ITGC-AC-07)."""
from __future__ import annotations

import csv
from datetime import date

from ..config import RCM_DIR
from ..exports import P
from .access import load_accounts, load_hr, match_hr, KC
from .common import Context, TestResult, mark


def load_rules() -> list[dict]:
    with (RCM_DIR / "sod_rules.csv").open(encoding="utf-8", newline="") as fh:
        rules = list(csv.DictReader(fh))
    for r in rules:
        r["a"] = set(r["role_a"].split("|"))
        r["b"] = set(r["role_b"].split("|"))
    return rules


def person_entitlements(ctx: Context) -> dict[str, dict]:
    """Combine ERP roles and GitHub team memberships per person (employee ID), or per account if unmatched."""
    hr_by_id, hr_by_email = load_hr(ctx)
    people: dict[str, dict] = {}

    def slot(key: str, label: str) -> dict:
        return people.setdefault(key, {"label": label, "entitlements": set(), "accounts": set()})

    kc = {a["account"]: a for a in load_accounts(ctx) if a["system"] == KC}
    for username, roles in ctx.ev.json(P["kc_roles"]).items():
        a = kc.get(username)
        if not a or not a["enabled"]:
            continue
        emp, _ = match_hr(a, hr_by_id, hr_by_email)
        key = emp["employee_id"] if emp else f"acct:{username}"
        s = slot(key, f"{emp['display_name']} ({emp['department']}, {emp['job_title']})" if emp else
                 f"{username} (no HR record)")
        s["entitlements"].update(roles)
        s["accounts"].add(f"keycloak:{username}")
    idmap = {r["account"].lower(): r["employee_id"] for r in ctx.ev.csv(P["ref_idmap"]) if r["system"] == "github"}
    for team, members in ctx.ev.json(P["gh_teams"]).items():
        for login in members:
            emp = hr_by_id.get(idmap.get(login.lower(), ""))
            key = emp["employee_id"] if emp else f"acct:github:{login}"
            s = slot(key, f"{emp['display_name']} ({emp['department']}, {emp['job_title']})" if emp else
                     f"{login} (GitHub, no identity mapping)")
            s["entitlements"].add(f"github:{team}")
            s["accounts"].add(f"github:{login}")
    return people


def test_ac07(ctx: Context) -> TestResult:
    rules = load_rules()
    people = person_entitlements(ctx)
    mitigations = {(m["rule_id"], m["account"]): m for m in ctx.ev.csv(P["ref_sod_mit"])
                   if m.get("rule_id") and (not m.get("expires_on") or date.fromisoformat(m["expires_on"]) >= ctx.as_of.date())}
    items, exceptions, mitigated = [], [], []
    for key in sorted(people):
        p = people[key]
        hits = [r for r in rules if p["entitlements"] & r["a"] and p["entitlements"] & r["b"]]
        accounts = sorted(p["accounts"])
        # Cite the ERP account when there is one; otherwise the GitHub login.
        account = next((acc.split(":", 1)[1] for acc in accounts if acc.startswith("keycloak:")),
                       accounts[0].split(":", 1)[1])
        open_hits = 0
        for r in hits:
            row = {"item": account, "system": r["system_scope"], "attribute": "S1", "rule_id": r["rule_id"],
                   "detail": f"{r['rule_id']} {sorted(p['entitlements'] & r['a'])} + {sorted(p['entitlements'] & r['b'])}: "
                             f"{r['conflict_description']} Holder: {p['label']}", "severity": r["risk_rating"]}
            m = mitigations.get((r["rule_id"], account))
            if m:
                row["detail"] += f" Mitigated by: {m['compensating_control']} (approved {m['approved_on']} by {m['approved_by']})"
                mitigated.append(row)
            else:
                open_hits += 1
                exceptions.append(row)
        items.append({"person": p["label"], "accounts": ", ".join(accounts),
                      "entitlements": ", ".join(sorted(p["entitlements"])),
                      "rules_hit": ", ".join(r["rule_id"] for r in hits) or "none",
                      "S1": mark(not hits) if (not hits or open_hits) else "M"})
    return TestResult(
        control_id="ITGC-AC-07", workpaper="WP-AC-07", title="Segregation of duties",
        test_type="Test of operating effectiveness - full population rule scan",
        objective="No user holds conflicting roles unless a compensating control mitigates the risk.",
        procedures=["Combined each person's enabled ERP roles and GitHub team memberships through the HR roster "
                    "and the GitHub identity map.",
                    f"Evaluated {len(rules)} SoD rules (rcm/sod_rules.csv) against every person.",
                    "Agreed any conflict to the CFO-approved SoD risk acceptances and their expiry dates."],
        attributes=[("S1", "No conflicting role combination (M = conflict covered by an approved mitigation)")],
        population_desc="People holding ERP roles or GitHub team memberships", population_size=len(people),
        sample_size=None, sample_basis="Full population (no sampling)", items=items, exceptions=exceptions,
        mitigated=mitigated, evidence=[P["kc_roles"], P["gh_teams"], P["ref_idmap"], P["ref_sod_mit"], P["hr_roster"]],
        metrics={"people_scanned": len(people), "rules": len(rules), "sod_conflicts": len(exceptions),
                 "sod_mitigated": len(mitigated),
                 "high_risk_conflicts": sum(1 for e in exceptions if e["severity"] == "High")},
    )
