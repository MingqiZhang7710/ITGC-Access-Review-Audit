"""Turn test exceptions into a remediation plan and apply it to the simulated systems.

Live connectors apply the same plan to Keycloak, GitHub and Entra ID. Each action records
what was changed so that the retest can be traced back to the exception it closes.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

from .analytics.access import ENTRA, KC
from .analytics.common import TestResult

# For each SoD rule, the entitlement that is removed (the approval side or the admin role).
SOD_REMOVE = {"SOD-01": "ap_payment_approve", "SOD-02": "ap_payment_approve", "SOD-03": "gl_journal_approve",
              "SOD-05": "po_approve", "SOD-06": "po_create", "SOD-07": "erp_user_admin",
              "SOD-08": "github:repo-admins"}
# Management accepts this conflict instead (a three-person payroll team cannot segregate fully).
SOD_ACCEPT = {"SOD-04": "Each payroll cycle the HR Director reviews the payroll change report against approved "
                        "HR forms and signs the register before release (compensating detective control)."}
# Orphans that management decided to keep as registered service accounts.
REGISTER_INSTEAD = {"svc-legacy-ftp": ("Infrastructure Lead", "Carrier EDI file transfer (legacy SFTP bridge)")}

PROTECTION = {
    "required_status_checks": {"strict": False, "contexts": ["test", "ticket-link"]},
    "enforce_admins": {"enabled": True},
    "required_pull_request_reviews": {"dismiss_stale_reviews": True, "require_code_owner_reviews": False,
                                      "required_approving_review_count": 1, "require_last_push_approval": True},
    "restrictions": None,
    "allow_force_pushes": {"enabled": False},
    "allow_deletions": {"enabled": False},
}


def _action(control, system, action, target, detail, **extra) -> dict:
    return {"control": control, "system": system, "action": action, "target": target, "detail": detail, **extra}


def build_plan(results: list[TestResult]) -> list[dict]:
    by = {r.control_id: r for r in results}
    plan: list[dict] = []
    seen: set[tuple] = set()

    def add(a: dict) -> None:
        key = (a["system"], a["action"], a["target"], a.get("entitlement"))
        if key not in seen:
            seen.add(key)
            plan.append(a)

    def sys_of(e: dict) -> str:
        return "entra" if e["system"] == ENTRA else "keycloak"

    for e in by["ITGC-AC-01"].exceptions:
        if e["attribute"] in ("A1", "A2"):
            add(_action("ITGC-AC-01", sys_of(e), "disable_account", e["item"], "Leaver account disabled"))
            if e["system"] == ENTRA:
                add(_action("ITGC-AC-01", "entra", "remove_all_privileged", e["item"],
                            "Leaver removed from privileged groups"))
        elif e["attribute"] == "A3":
            add(_action("ITGC-AC-01", "process", "open_incident", e["item"],
                        "Security incident opened to review activity after termination (sign-in logs, mailbox, files)"))
    for e in by["ITGC-AC-02"].exceptions:
        local = e["item"].split("@")[0]
        if local in REGISTER_INSTEAD:
            owner_title, purpose = REGISTER_INSTEAD[local]
            add(_action("ITGC-AC-02", "register", "register_service_account", e["item"],
                        f"Registered with an owner after review: {purpose}", owner_title=owner_title,
                        purpose=purpose, account_system=sys_of(e)))
        else:
            add(_action("ITGC-AC-02", sys_of(e), "disable_account", e["item"], "Unowned account disabled"))
    for e in by["ITGC-AC-04"].exceptions:
        add(_action("ITGC-AC-04", sys_of(e), "disable_account", e["item"], "Dormant account disabled"))
    for e in by["ITGC-AC-05"].exceptions:
        if e["attribute"] == "P1":
            ents = e["detail"].split(" for ", 1)[1].split(" (")[0].split(", ")
            for ent in ents:
                add(_action("ITGC-AC-05", sys_of(e), "remove_entitlement", e["item"],
                            "Unauthorized privileged entitlement removed", entitlement=ent))
        else:
            unauthorized = any(x["item"] == e["item"] and x["attribute"] == "P1" for x in by["ITGC-AC-05"].exceptions)
            if not unauthorized:
                add(_action("ITGC-AC-05", sys_of(e), "require_mfa", e["item"],
                            "MFA registered (Entra) or OTP enrolment enforced (Keycloak)"))
    for e in by["ITGC-AC-06"].exceptions:
        ent = e["detail"].split("'")[1]
        add(_action("ITGC-AC-06", sys_of(e), "remove_entitlement", e["item"], "Former-role entitlement removed",
                    entitlement=ent))
    for e in by["ITGC-AC-07"].exceptions:
        rule = e["rule_id"]
        if rule in SOD_ACCEPT:
            add(_action("ITGC-AC-07", "register", "accept_sod_risk", e["item"],
                        "Conflict accepted by the CFO with a compensating control", rule_id=rule,
                        compensating_control=SOD_ACCEPT[rule]))
        elif rule == "SOD-08":
            add(_action("ITGC-AC-07", "github", "remove_team_member", e["item"], "Removed from repo-admins",
                        entitlement="repo-admins"))
        else:
            add(_action("ITGC-AC-07", "keycloak", "remove_entitlement", e["item"], f"{rule} conflict resolved",
                        entitlement=SOD_REMOVE[rule]))
    if not by["ITGC-AC-03"].passed:
        add(_action("ITGC-AC-03", "process", "launch_campaign", "next quarter",
                    "Recertification tool routes accounts without an employee ID to their registered owner; "
                    "IT tracks revocations to closure"))
    if any(not by[c].passed for c in ("ITGC-CM-01", "ITGC-CM-02", "ITGC-CM-03", "ITGC-CM-04")):
        add(_action("ITGC-CM-04", "github", "protect_branch", "main",
                    "Branch protection: PR + 1 non-author approval, stale approvals dismissed, last-push approval, "
                    "required checks 'test' and 'ticket-link', enforced for admins, no force pushes",
                    protection=PROTECTION))
    return plan


# --------------------------------------------------------------------------- simulated systems

class _ByPrefix(dict):
    def __getitem__(self, upn: str):
        return super().__getitem__(upn.split("@")[0].lower())


def apply_simulated(sc, plan: list[dict], remediation_date: date):
    """Return a remediated copy of the scenario."""
    sc = copy.deepcopy(sc)
    # Entra targets are matched by UPN prefix: a live tenant uses its own domain.
    entra = _ByPrefix({u["userPrincipalName"].split("@")[0].lower(): u for u in sc.entra["users"]})
    kc = {u["username"]: u for u in sc.keycloak["users"]}
    roles = sc.keycloak["role_mappings"]
    log = []
    for a in plan:
        t, done = a["target"], True
        if a["action"] == "disable_account":
            if a["system"] == "entra":
                entra[t]["accountEnabled"] = False
            else:
                kc[t]["enabled"] = False
        elif a["action"] == "remove_all_privileged":
            for members in sc.entra["groups"].values():
                if entra[t]["id"] in members:
                    members.remove(entra[t]["id"])
        elif a["action"] == "remove_entitlement":
            if a["system"] == "entra":
                members = sc.entra["groups"][a["entitlement"]]
                if entra[t]["id"] in members:
                    members.remove(entra[t]["id"])
            else:
                roles[t] = [r for r in roles.get(t, []) if r != a["entitlement"]]
        elif a["action"] == "require_mfa":
            if a["system"] == "entra":
                sc.entra["auth_methods"][entra[t]["id"]] = ["password", "microsoftAuthenticator"]
            else:
                kc[t]["requiredActions"] = sorted(set(kc[t]["requiredActions"]) | {"CONFIGURE_TOTP"})
        elif a["action"] == "register_service_account":
            owner = next(e for e in sc.hr if e["job_title"] == a["owner_title"] and e["status"] == "Active")
            sc.reference["service_accounts"].append({
                "system": a["account_system"], "account": t.split("@")[0], "owner_employee_id": owner["employee_id"],
                "purpose": a["purpose"], "approved_on": remediation_date.isoformat(), "interactive": "No"})
        elif a["action"] == "accept_sod_risk":
            sc.reference["sod_mitigations"].append({
                "rule_id": a["rule_id"], "account": t, "compensating_control": a["compensating_control"],
                "approved_by": "Chief Financial Officer", "approved_on": remediation_date.isoformat(),
                "expires_on": (remediation_date + timedelta(days=365)).isoformat()})
        elif a["action"] == "remove_team_member":
            team = sc.github["teams"][a["entitlement"]]
            if t in team:
                team.remove(t)
        elif a["action"] == "protect_branch":
            sc.github["branch_protection"] = a["protection"]
        elif a["action"] in ("launch_campaign", "open_incident"):
            done = True    # process actions: the campaign runs in the retest window; incidents are logged
        else:
            done = False
        log.append(dict(a, status="Done" if done else "Not applied", applied_on=remediation_date.isoformat()))
    sc["remediation_log"] = log
    return sc
