"""User access review: HR roster vs Entra ID vs Keycloak (ITGC-AC-01, 02, 04, 05, 06)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from ..exports import P
from ..sampling import decide
from .common import Context, TestResult, mark, ts

ENTRA, KC = "Entra ID", "Keycloak ERP"
PRIV_ROLES = {"erp_user_admin", "erp_config_admin"}


def _first(values):
    return values[0] if values else None


def load_accounts(ctx: Context) -> list[dict]:
    """Normalize both identity stores into one account list."""
    ev = ctx.ev
    out = []
    for u in ev.json(P["entra_users"])["value"]:
        sia = u.get("signInActivity") or {}
        out.append({"system": ENTRA, "account": u["userPrincipalName"], "id": u["id"],
                    "enabled": bool(u["accountEnabled"]), "employee_id": u.get("employeeId"),
                    "email": (u.get("mail") or "").lower() or None, "created": ts(u.get("createdDateTime")),
                    "last_login": ts(sia.get("lastSuccessfulSignInDateTime"))})
    for u in ev.json(P["kc_users"]):
        attrs = u.get("attributes") or {}
        out.append({"system": KC, "account": u["username"], "id": u["id"], "enabled": bool(u["enabled"]),
                    "employee_id": _first(attrs.get("employee_id")),
                    "email": (u.get("email") or "").lower() or None,
                    "created": datetime.fromtimestamp(u["createdTimestamp"] / 1000, tz=timezone.utc),
                    "last_login": ts(_first(attrs.get("last_login_at")))})
    return out


def load_hr(ctx: Context) -> tuple[dict, dict]:
    rows = ctx.ev.csv(P["hr_roster"])
    return {r["employee_id"]: r for r in rows}, {r["email"].lower(): r for r in rows}


def match_hr(acct: dict, hr_by_id: dict, hr_by_email: dict) -> tuple[dict | None, str]:
    if acct["employee_id"] and acct["employee_id"] in hr_by_id:
        return hr_by_id[acct["employee_id"]], "employee ID"
    if acct["email"] and acct["email"] in hr_by_email:
        return hr_by_email[acct["email"]], "email"
    return None, ""


def _local(account: str) -> str:
    return account.split("@")[0].lower()


def service_register(ctx: Context) -> dict:
    return {(r["system"], r["account"].lower()): r for r in ctx.ev.csv(P["ref_svc"])}


def _svc_key(acct: dict) -> tuple[str, str]:
    return ("entra" if acct["system"] == ENTRA else "keycloak", _local(acct["account"]))


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


# --------------------------------------------------------------------------- AC-01

def test_ac01(ctx: Context) -> TestResult:
    hr_by_id, hr_by_email = load_hr(ctx)
    accts = load_accounts(ctx)
    lookback = ctx.as_of.date() - timedelta(days=ctx.t("termination_lookback_days"))
    leavers = sorted([r for r in hr_by_id.values() if r["status"] == "Terminated"
                      and _d(r["termination_date"]) >= lookback], key=lambda r: r["employee_id"])
    items, exceptions = [], []
    persons = set()
    period_start = ctx.period[0]
    for r in leavers:
        mine = [a for a in accts if match_hr(a, hr_by_id, hr_by_email)[0] is r]
        term_end = datetime.combine(_d(r["termination_date"]), datetime.max.time(), tzinfo=timezone.utc)
        entra = [a for a in mine if a["system"] == ENTRA]
        kc = [a for a in mine if a["system"] == KC]
        a1 = all(not a["enabled"] for a in entra) if entra else None
        a2 = all(not a["enabled"] for a in kc) if kc else None
        # Sign-ins after termination that fall inside the tested period (earlier ones were tested before).
        late = [a for a in mine if a["last_login"] and a["last_login"] > term_end and a["last_login"] >= period_start]
        a3 = not late
        items.append({"employee_id": r["employee_id"], "name": r["display_name"], "department": r["department"],
                      "termination_date": r["termination_date"],
                      "entra_account": ", ".join(a["account"] for a in entra) or "none",
                      "keycloak_account": ", ".join(a["account"] for a in kc) or "none",
                      "A1": mark(a1), "A2": mark(a2), "A3": mark(a3)})
        for a in mine:
            if a["enabled"]:
                persons.add(r["employee_id"])
                exceptions.append({"item": a["account"], "system": a["system"], "attribute": "A1" if a["system"] == ENTRA else "A2",
                                   "detail": f"Account enabled {(ctx.as_of.date() - _d(r['termination_date'])).days} days "
                                             f"after termination on {r['termination_date']} ({r['department']}, {r['job_title']})",
                                   "employee_id": r["employee_id"], "severity": "High"})
        for a in late:
            persons.add(r["employee_id"])
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "A3",
                               "detail": f"Successful sign-in {a['last_login']:%Y-%m-%d %H:%M} UTC after termination "
                                         f"on {r['termination_date']}", "employee_id": r["employee_id"],
                               "severity": "High"})
    return TestResult(
        control_id="ITGC-AC-01", workpaper="WP-AC-01", title="Terminated-user access removal",
        test_type="Test of operating effectiveness - full population reconciliation",
        objective="Access for terminated workers is removed promptly.",
        procedures=[
            "Obtained the HRIS worker export and agreed its record count to the WF-001 headcount report.",
            f"Selected every worker with a termination date from {lookback} to {ctx.as_of.date()}.",
            "Matched each leaver to Entra ID and Keycloak accounts by employee ID, then by email.",
            "Inspected account status and the last successful sign-in for every matched account.",
        ],
        attributes=[("A1", "Entra ID account disabled (or no account)"),
                    ("A2", "Keycloak ERP account disabled (or no account)"),
                    ("A3", "No successful sign-in after the termination date during the tested period")],
        population_desc=f"HR terminations with termination date in the {ctx.t('termination_lookback_days')}-day lookback",
        population_size=len(leavers), sample_size=None,
        sample_basis="Automated reconciliation of the full population (no sampling)",
        items=items, exceptions=exceptions, evidence=[P["hr_roster"], P["hr_headcount"], P["entra_users"], P["kc_users"]],
        metrics={"terminations_in_scope": len(leavers),
                 "entra_terminated_enabled": sum(1 for e in exceptions if e["attribute"] == "A1"),
                 "keycloak_terminated_enabled": sum(1 for e in exceptions if e["attribute"] == "A2"),
                 "post_termination_signins": sum(1 for e in exceptions if e["attribute"] == "A3"),
                 "terminated_enabled_accounts": sum(1 for e in exceptions if e["attribute"] in ("A1", "A2")),
                 "persons_with_exception": len(persons)},
    )


# --------------------------------------------------------------------------- AC-02

def test_ac02(ctx: Context) -> TestResult:
    hr_by_id, hr_by_email = load_hr(ctx)
    reg = service_register(ctx)
    accts = [a for a in load_accounts(ctx) if a["enabled"]]
    items, exceptions = [], []
    counts = {"hr": 0, "service": 0, "orphan": 0}
    for a in sorted(accts, key=lambda a: (a["system"], a["account"])):
        emp, how = match_hr(a, hr_by_id, hr_by_email)
        svc = reg.get(_svc_key(a))
        owner_ok = None
        if emp:
            counts["hr"] += 1
            result = f"HR worker {emp['employee_id']} ({emp['status']}) by {how}"
        elif svc:
            counts["service"] += 1
            owner = hr_by_id.get(svc["owner_employee_id"] or "")
            owner_ok = bool(owner and owner["status"] != "Terminated")
            result = f"Registered service account, owner {svc['owner_employee_id']}"
            if not owner_ok:
                exceptions.append({"item": a["account"], "system": a["system"], "attribute": "B2",
                                   "detail": "Service account owner is not an active worker", "severity": "Medium"})
        else:
            counts["orphan"] += 1
            last = f"{a['last_login']:%Y-%m-%d}" if a["last_login"] else "never"
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "B1",
                               "detail": f"No HR record and not in the service-account register "
                                         f"(created {a['created']:%Y-%m-%d}, last sign-in {last})",
                               "severity": "Medium"})
            result = "UNMATCHED"
        items.append({"system": a["system"], "account": a["account"], "result": result,
                      "B1": mark(bool(emp or svc)), "B2": mark(owner_ok)})
    return TestResult(
        control_id="ITGC-AC-02", workpaper="WP-AC-02", title="Account ownership (orphan accounts)",
        test_type="Test of operating effectiveness - full population reconciliation",
        objective="Every account belongs to an HR worker or a registered, owned service account.",
        procedures=["Agreed the Entra ID and Keycloak user counts to the $count / users/count endpoints.",
                    "Matched every enabled account to the HR roster by employee ID, then email.",
                    "Matched the rest to the service-account register and checked that each owner is active."],
        attributes=[("B1", "Account traces to an HR worker or a registered service account"),
                    ("B2", "Service-account owner is an active worker")],
        population_desc="All enabled accounts in Entra ID and the Keycloak ERP realm",
        population_size=len(accts), sample_size=None, sample_basis="Full population (no sampling)",
        items=items, exceptions=exceptions, evidence=[P["entra_users"], P["kc_users"], P["hr_roster"], P["ref_svc"]],
        metrics={"enabled_accounts": len(accts),
                 "entra_enabled_accounts": sum(1 for a in accts if a["system"] == ENTRA),
                 "keycloak_enabled_accounts": sum(1 for a in accts if a["system"] == KC),
                 "orphans": counts["orphan"],
                 "entra_orphans": sum(1 for e in exceptions if e["attribute"] == "B1" and e["system"] == ENTRA),
                 "keycloak_orphans": sum(1 for e in exceptions if e["attribute"] == "B1" and e["system"] == KC),
                 "service_accounts": counts["service"]},
    )


# --------------------------------------------------------------------------- AC-04

def test_ac04(ctx: Context) -> TestResult:
    hr_by_id, hr_by_email = load_hr(ctx)
    limit = ctx.t("dormant_days")
    cutoff = ctx.as_of - timedelta(days=limit)
    pop = []
    for a in load_accounts(ctx):
        emp, _ = match_hr(a, hr_by_id, hr_by_email)
        if a["enabled"] and emp and emp["status"] in ("Active", "Leave"):
            pop.append((a, emp))
    items, exceptions = [], []
    for a, emp in sorted(pop, key=lambda x: (x[0]["system"], x[0]["account"])):
        young = a["created"] and a["created"] > cutoff
        if a["last_login"]:
            days = (ctx.as_of - a["last_login"]).days
            dormant = days > limit
            shown = str(days)
        else:
            dormant = not young
            shown = "never"
        items.append({"system": a["system"], "account": a["account"], "hr_status": emp["status"],
                      "last_sign_in": f"{a['last_login']:%Y-%m-%d}" if a["last_login"] else "never",
                      "days_inactive": shown, "created": f"{a['created']:%Y-%m-%d}",
                      "D1": "n/a" if young and not a["last_login"] else mark(not dormant)})
        if dormant:
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "D1",
                               "detail": (f"No successful sign-in for {shown} days" if shown != "never" else
                                          f"Never signed in; created {a['created']:%Y-%m-%d}")
                                         + f"; HR status {emp['status']}", "severity": "Medium"})
    return TestResult(
        control_id="ITGC-AC-04", workpaper="WP-AC-04", title=f"Dormant accounts ({limit}+ days)",
        test_type="Test of operating effectiveness - full population recomputation",
        objective=f"Interactive accounts inactive for more than {limit} days are disabled.",
        procedures=[f"Selected enabled accounts that belong to Active or Leave workers in HR "
                    "(terminated and unmatched accounts are tested in WP-AC-01 and WP-AC-02).",
                    "Recomputed days since the last successful sign-in at the as-of time.",
                    f"Excluded accounts created within {limit} days that have not signed in yet."],
        attributes=[("D1", f"Last successful sign-in within {limit} days")],
        population_desc="Enabled accounts of active workers in Entra ID and Keycloak",
        population_size=len(pop), sample_size=None, sample_basis="Full population (no sampling)",
        items=items, exceptions=exceptions, evidence=[P["entra_users"], P["kc_users"], P["hr_roster"]],
        metrics={"accounts_tested": len(pop),
                 "entra_dormant": sum(1 for e in exceptions if e["system"] == ENTRA),
                 "keycloak_dormant": sum(1 for e in exceptions if e["system"] == KC),
                 "dormant": len(exceptions)},
        ipe_notes=["Entra signInActivity requires an Entra ID P1/P2 licence; see the manifest note for its source."],
    )


# --------------------------------------------------------------------------- AC-05

def privileged_holders(ctx: Context) -> list[dict]:
    accts = {(a["system"], a["id"]): a for a in load_accounts(ctx)}
    by_upn = {a["account"]: a for a in accts.values() if a["system"] == ENTRA}
    holders: dict[tuple, dict] = {}
    for g in ctx.ev.json(P["entra_groups"])["value"]:
        for m in g["members"]:
            a = accts.get((ENTRA, m["id"])) or by_upn.get(m.get("userPrincipalName"))
            if a and a["enabled"]:
                holders.setdefault((ENTRA, a["account"]), {"acct": a, "entitlements": []})["entitlements"].append(
                    g["displayName"])
    kc_by_name = {a["account"]: a for a in accts.values() if a["system"] == KC}
    for username, roles in ctx.ev.json(P["kc_roles"]).items():
        a = kc_by_name.get(username)
        priv = sorted(set(roles) & PRIV_ROLES)
        if a and a["enabled"] and priv:
            holders[(KC, username)] = {"acct": a, "entitlements": priv}
    return [holders[k] for k in sorted(holders)]


def test_ac05(ctx: Context) -> TestResult:
    hr_by_id, hr_by_email = load_hr(ctx)
    svc = service_register(ctx)
    register = ctx.ev.csv(P["ref_priv"])
    mfa = {r["id"]: r for r in ctx.ev.json(P["entra_mfa"])["value"]}
    creds = ctx.ev.json(P["kc_creds"])
    holders = privileged_holders(ctx)

    def authorized(acct: dict, emp: dict | None, ent: str) -> bool:
        system = "entra" if acct["system"] == ENTRA else "keycloak"
        for r in register:
            if r["system"] != system or r["entitlement"] != ent:
                continue
            if emp and r["employee_id"] == emp["employee_id"]:
                return True
            if not r["employee_id"] and _local(r["account"]) == _local(acct["account"]):
                return True
        return False

    items, exceptions = [], []
    no_mfa = unauth = 0
    for h in holders:
        a = h["acct"]
        emp, _ = match_hr(a, hr_by_id, hr_by_email)
        is_svc = _svc_key(a) in svc
        bad = [e for e in h["entitlements"] if not authorized(a, emp if emp and emp["status"] != "Terminated" else None, e)]
        if a["system"] == ENTRA:
            reg = mfa.get(a["id"], {})
            has_mfa = bool(reg.get("isMfaRegistered"))
            mfa_text = ", ".join(reg.get("methodsRegistered") or []) or "none"
        else:
            c = creds.get(a["account"], {})
            enforced = "CONFIGURE_TOTP" in (c.get("requiredActions") or [])
            has_mfa = "otp" in (c.get("credentials") or []) or enforced
            mfa_text = "otp" if "otp" in (c.get("credentials") or []) else ("OTP enrolment enforced at next sign-in"
                                                                           if enforced else "none")
        mfa_ok = None if is_svc else has_mfa
        items.append({"system": a["system"], "account": a["account"],
                      "holder": f"{emp['display_name']} - {emp['job_title']} ({emp['status']})" if emp else
                                ("registered service account" if is_svc else "no HR record"),
                      "privileged_entitlements": ", ".join(h["entitlements"]), "mfa_methods": mfa_text,
                      "P1": mark(not bad), "P2": mark(mfa_ok)})
        if bad:
            unauth += 1
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "P1",
                               "detail": f"Not on the approved privileged-access register for {', '.join(bad)}"
                                         + (f" ({emp['department']}, {emp['job_title']}, {emp['status']})" if emp else
                                            " (no HR record)"), "severity": "High"})
        if mfa_ok is False:
            no_mfa += 1
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "P2",
                               "detail": "Privileged human account without a registered MFA method", "severity": "High"})
    return TestResult(
        control_id="ITGC-AC-05", workpaper="WP-AC-05", title="Privileged access and MFA",
        test_type="Test of operating effectiveness - full population",
        objective="Only authorized IT personnel hold administrative access, and all of it uses MFA.",
        procedures=["Listed the enabled members of every GRP-PRIV-* Entra group and every Keycloak user holding "
                    "erp_user_admin or erp_config_admin.",
                    "Agreed each privileged entitlement to the approved privileged-access register.",
                    "Inspected MFA registration (Entra userRegistrationDetails; Keycloak OTP credential or "
                    "enforced CONFIGURE_TOTP action). Non-interactive service accounts are marked n/a."],
        attributes=[("P1", "Privileged entitlement approved on the register for an active worker"),
                    ("P2", "Privileged human account has MFA registered or enforced")],
        population_desc="Enabled holders of privileged Entra groups and Keycloak admin roles",
        population_size=len(holders), sample_size=None, sample_basis="Full population (no sampling)",
        items=items, exceptions=exceptions,
        evidence=[P["entra_groups"], P["entra_mfa"], P["kc_roles"], P["kc_creds"], P["ref_priv"], P["hr_roster"]],
        metrics={"privileged_accounts": len(holders),
                 "entra_privileged": sum(1 for h in holders if h["acct"]["system"] == ENTRA),
                 "keycloak_privileged": sum(1 for h in holders if h["acct"]["system"] == KC),
                 "unauthorized_privileged": unauth, "privileged_without_mfa": no_mfa},
    )


# --------------------------------------------------------------------------- AC-06

def entitlements_by_account(ctx: Context) -> list[tuple[dict, str]]:
    """(account, entitlement) pairs for enabled accounts: ERP roles and privileged Entra groups."""
    accts = load_accounts(ctx)
    by = {(a["system"], a["account"]): a for a in accts}
    out = []
    for username, roles in ctx.ev.json(P["kc_roles"]).items():
        a = by.get((KC, username))
        if a and a["enabled"]:
            out += [(a, r) for r in roles]
    ids = {a["id"]: a for a in accts if a["system"] == ENTRA}
    for g in ctx.ev.json(P["entra_groups"])["value"]:
        for m in g["members"]:
            a = ids.get(m["id"])
            if a and a["enabled"]:
                out.append((a, g["displayName"]))
    return out


def test_ac06(ctx: Context) -> TestResult:
    hr_by_id, hr_by_email = load_hr(ctx)
    matrix: dict[str, set] = {}
    for r in ctx.ev.csv(P["ref_matrix"]):
        matrix.setdefault(r["department"], set()).add(r["allowed_entitlement"])
    lookback = ctx.as_of.date() - timedelta(days=ctx.t("transfer_lookback_days"))
    movers = sorted([r for r in hr_by_id.values() if r["transfer_date"] and _d(r["transfer_date"]) >= lookback
                     and r["status"] != "Terminated"], key=lambda r: r["employee_id"])
    ents = entitlements_by_account(ctx)
    items, exceptions = [], []
    for r in movers:
        mine = [(a, e) for a, e in ents if match_hr(a, hr_by_id, hr_by_email)[0] is r]
        new_ok, old_ok = matrix.get(r["department"], set()), matrix.get(r["prior_department"], set())
        residual = [(a, e) for a, e in mine if e not in new_ok and e in old_ok]
        other = [(a, e) for a, e in mine if e not in new_ok and e not in old_ok]
        items.append({"employee_id": r["employee_id"], "name": r["display_name"],
                      "from": f"{r['prior_department']} / {r['prior_job_title']}",
                      "to": f"{r['department']} / {r['job_title']}", "transfer_date": r["transfer_date"],
                      "current_entitlements": ", ".join(sorted(e for _, e in mine)) or "none",
                      "T1": mark(not residual), "T2": mark(not other)})
        for a, e in residual:
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "T1",
                               "detail": f"Retains '{e}' from former role {r['prior_job_title']} "
                                         f"({r['prior_department']}) {(ctx.as_of.date() - _d(r['transfer_date'])).days} "
                                         f"days after transfer to {r['department']}", "severity": "Medium"})
        for a, e in other:
            exceptions.append({"item": a["account"], "system": a["system"], "attribute": "T2",
                               "detail": f"'{e}' is not permitted for {r['department']} or {r['prior_department']}",
                               "severity": "Medium"})
    return TestResult(
        control_id="ITGC-AC-06", workpaper="WP-AC-06", title="Access changes on transfer",
        test_type="Test of operating effectiveness - full population of transfers",
        objective="Former-role access is removed when a worker transfers.",
        procedures=[f"Selected every HR transfer dated from {lookback} to {ctx.as_of.date()}.",
                    "Compared each mover's current ERP roles and privileged groups to the role matrix of the new "
                    "and former departments."],
        attributes=[("T1", "No entitlement retained that only the former department permits"),
                    ("T2", "No entitlement outside the role matrix of either department")],
        population_desc="HR transfers in the lookback window", population_size=len(movers), sample_size=None,
        sample_basis="Full population (no sampling)", items=items, exceptions=exceptions,
        evidence=[P["hr_roster"], P["kc_roles"], P["entra_groups"], P["ref_matrix"]],
        metrics={"transfers_in_scope": len(movers),
                 "residual_entitlements": sum(1 for e in exceptions if e["attribute"] == "T1"),
                 "movers_with_residual": len({e["item"].split("@")[0] for e in exceptions})},
    )


__all__ = ["test_ac01", "test_ac02", "test_ac04", "test_ac05", "test_ac06", "load_accounts", "load_hr",
           "match_hr", "entitlements_by_account", "decide"]
