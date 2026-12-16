"""Write a scenario's system state as raw exports shaped like each system's API output.

Live connectors write the same relative paths. The analytics therefore never know
whether a population came from a simulated export or from a live API.
"""
from __future__ import annotations

from pathlib import Path

from .evidence import Capture

P = {
    "hr_roster": "hris/hr_roster.csv",
    "hr_headcount": "hris/headcount_report.json",
    "entra_users": "entra/users.json",
    "entra_groups": "entra/privileged_group_members.json",
    "entra_mfa": "entra/user_registration_details.json",
    "kc_users": "keycloak/users.json",
    "kc_roles": "keycloak/role_mappings.json",
    "kc_creds": "keycloak/credentials.json",
    "gh_pulls": "github/merged_pulls.json",
    "gh_commits": "github/main_commits.json",
    "gh_protection": "github/branch_protection_main.json",
    "gh_teams": "github/team_members.json",
    "tickets": "tickets/change_tickets.json",
    "backup_jobs": "backup/backup_jobs.csv",
    "backup_reviews": "backup/daily_reviews.csv",
    "recert": "recert/campaign.json",
    "ref_svc": "reference/service_account_register.csv",
    "ref_priv": "reference/privileged_access_register.csv",
    "ref_matrix": "reference/role_matrix.csv",
    "ref_idmap": "reference/identity_map.csv",
    "ref_sod_mit": "reference/sod_mitigations.csv",
}

HR_FIELDS = ["employee_id", "first_name", "last_name", "display_name", "email", "department", "job_title",
             "manager_id", "employment_type", "status", "hire_date", "termination_date", "transfer_date",
             "prior_department", "prior_job_title", "location"]


def hr_rows(sc) -> list[dict]:
    return [{k: (e[k].isoformat() if hasattr(e[k], "isoformat") else e[k]) for k in HR_FIELDS}
            for e in sorted(sc.hr, key=lambda e: e["employee_id"])]


def mfa_rows(sc) -> list[dict]:
    rows = []
    for u in sc.entra["users"]:
        methods = sc.entra["auth_methods"].get(u["id"], [])
        rows.append({"id": u["id"], "userPrincipalName": u["userPrincipalName"],
                     "methodsRegistered": [m for m in methods if m != "password"],
                     "isMfaRegistered": any(m != "password" for m in methods)})
    return rows


def write_hr_and_reference(cap: Capture, sc, *, extracted_at: str) -> None:
    rows = hr_rows(sc)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("Active", "Leave", "Terminated")}
    cap.write(P["hr_headcount"], {"report": "Workforce headcount by status", "as_of": sc.meta["as_of"],
                                  "counts": counts, "total": len(rows)},
              source="HRIS (Faker-generated)", query="Standard report WF-001 Headcount by status",
              record_count=len(counts), extracted_at=extracted_at)
    cap.write(P["hr_roster"], rows, source="HRIS (Faker-generated)",
              query="Worker export: all workers, all statuses, terminations in last 365 days",
              record_count=len(rows), control_total=len(rows), control_total_source="WF-001 headcount total",
              extracted_at=extracted_at)
    ref = sc.reference
    cap.write(P["ref_svc"], ref["service_accounts"], source="IT service-account register (SharePoint list)",
              query="All rows", record_count=len(ref["service_accounts"]), extracted_at=extracted_at)
    cap.write(P["ref_priv"], ref["privileged_register"], source="Privileged-access register (approved)",
              query="All approved rows", record_count=len(ref["privileged_register"]), extracted_at=extracted_at)
    matrix = [{"department": d, "allowed_entitlement": r} for d, rs in ref["role_matrix"].items() for r in rs]
    cap.write(P["ref_matrix"], matrix, source="Role matrix (approved by process owners)", query="All rows",
              record_count=len(matrix), extracted_at=extracted_at)
    cap.write(P["ref_idmap"], ref["identity_map"], source="Identity map (GitHub login to employee ID)",
              query="All rows", record_count=len(ref["identity_map"]), extracted_at=extracted_at)
    cap.write(P["ref_sod_mit"], ref.get("sod_mitigations") or [], source="SoD risk acceptances (CFO)",
              query="All approved rows", record_count=len(ref.get("sod_mitigations") or []),
              extracted_at=extracted_at)


def write_simulated(sc, root: Path, *, extracted_at: str) -> Path:
    """Write every export for one window from the simulated scenario and seal the manifest."""
    return write_capture(sc, root, extracted_at=extracted_at)


def write_capture(sc, root: Path, *, extracted_at: str, live: dict | None = None,
                  meta_extra: dict | None = None) -> Path:
    """Write one window's exports. Systems named in ``live`` are extracted from their APIs:
    live = {"keycloak": Keycloak, "entra": Entra, "github": (GitHub, start, end)}."""
    live = live or {}
    cap = Capture.new(root)
    write_hr_and_reference(cap, sc, extracted_at=extracted_at)
    if "entra" in live:
        live["entra"].extract(cap, sc)
    else:
        _entra_sim(cap, sc, extracted_at)
    if "keycloak" in live:
        live["keycloak"].extract(cap)
    else:
        _kc_sim(cap, sc, extracted_at)
    if "github" in live:
        gh, start, end = live["github"]
        gh.extract(cap, start, end, sc.meta.get("ticket_prefix", "LFC"))
    else:
        _github_sim(cap, sc, extracted_at)
    _teams_ops_recert(cap, sc, extracted_at)
    meta = {"mode": "simulated" if not live else "hybrid-live (" + ", ".join(sorted(live)) + " live)",
            "window": sc.meta["window"], "as_of": sc.meta["as_of"],
            "period_start": sc.meta["period_start"], "period_end": sc.meta["period_end"],
            "company": sc.meta["company"],
            "github_repo": live["github"][0].repo if "github" in live else sc.github["repo"]}
    meta.update(meta_extra or {})
    cap.seal(meta)
    return root


def _entra_sim(cap: Capture, sc, extracted_at: str) -> None:
    domain_note = "Simulated export in Microsoft Graph v1.0 response shape"

    users = sc.entra["users"]
    cap.write(P["entra_users"], {"@odata.context": "https://graph.microsoft.com/v1.0/$metadata#users",
                                 "value": users},
              source="Microsoft Entra ID", record_count=len(users), control_total=len(users),
              control_total_source="GET /v1.0/users/$count",
              query="GET /v1.0/users?$select=id,userPrincipalName,displayName,accountEnabled,employeeId,"
                    "department,jobTitle,createdDateTime,signInActivity", extracted_at=extracted_at,
              notes=domain_note)
    by_id = {u["id"]: u for u in users}
    groups = [{"displayName": g, "members": [{"id": m, "userPrincipalName": by_id[m]["userPrincipalName"]}
                                             for m in members]}
              for g, members in sc.entra["groups"].items()]
    cap.write(P["entra_groups"], {"value": groups}, source="Microsoft Entra ID",
              query="GET /v1.0/groups?$filter=startswith(displayName,'GRP-PRIV-') then /members per group",
              record_count=sum(len(g["members"]) for g in groups), extracted_at=extracted_at, notes=domain_note)
    mfa = mfa_rows(sc)
    cap.write(P["entra_mfa"], {"value": mfa}, source="Microsoft Entra ID",
              query="GET /v1.0/reports/authenticationMethods/userRegistrationDetails",
              record_count=len(mfa), control_total=len(users), control_total_source="users export count",
              extracted_at=extracted_at, notes=domain_note)


def _kc_sim(cap: Capture, sc, extracted_at: str) -> None:
    kc = sc.keycloak
    cap.write(P["kc_users"], kc["users"], source="Keycloak (realm larkspur-erp)",
              query="GET /admin/realms/larkspur-erp/users?briefRepresentation=false&max=-1",
              record_count=len(kc["users"]), control_total=len(kc["users"]),
              control_total_source="GET /admin/realms/larkspur-erp/users/count", extracted_at=extracted_at,
              notes="Simulated export in Keycloak Admin REST API shape")
    roles = {u: sorted(r) for u, r in sorted(kc["role_mappings"].items())}
    cap.write(P["kc_roles"], roles, source="Keycloak (realm larkspur-erp)",
              query="GET /admin/realms/larkspur-erp/users/{id}/role-mappings/realm (per user)",
              record_count=sum(len(r) for r in roles.values()), extracted_at=extracted_at)
    creds = {u: {"credentials": c, "requiredActions": next((x["requiredActions"] for x in kc["users"]
                                                             if x["username"] == u), [])}
             for u, c in sorted(kc["credentials"].items())}
    cap.write(P["kc_creds"], creds, source="Keycloak (realm larkspur-erp)",
              query="GET /admin/realms/larkspur-erp/users/{id}/credentials (types only, no secrets)",
              record_count=len(creds), extracted_at=extracted_at)


def _github_sim(cap: Capture, sc, extracted_at: str) -> None:
    gh = sc.github
    cap.write(P["gh_pulls"], gh["pulls"], source=f"GitHub ({gh['repo']})",
              query=f"GET /repos/{gh['repo']}/pulls?state=closed&base=main, merged_at in "
                    f"[{gh['period_start']}, {gh['period_end']}], plus /reviews and /commits/{{sha}}/check-runs",
              record_count=len(gh["pulls"]), control_total=len(gh["pulls"]),
              control_total_source="GET /search/issues?q=repo:... is:pr is:merged base:main merged:<period> total_count",
              extracted_at=extracted_at, notes="Simulated export in GitHub REST API shape")
    cap.write(P["gh_commits"], gh["main_commits"], source=f"GitHub ({gh['repo']})",
              query=f"GET /repos/{gh['repo']}/commits?sha=main&since=..&until=.. plus /commits/{{sha}}/pulls",
              record_count=len(gh["main_commits"]), extracted_at=extracted_at)
    cap.write(P["gh_protection"], gh.get("branch_protection") or {"message": "Branch not protected", "status": "404"},
              source=f"GitHub ({gh['repo']})", query=f"GET /repos/{gh['repo']}/branches/main/protection",
              record_count=1, extracted_at=extracted_at)
    cap.write(P["tickets"], gh["tickets"], source="Change-ticket system",
              query="All change tickets created in or before the period", record_count=len(gh["tickets"]),
              extracted_at=extracted_at)


def _teams_ops_recert(cap: Capture, sc, extracted_at: str) -> None:
    gh = sc.github
    cap.write(P["gh_teams"], gh["teams"], source="GitHub organization (simulated)",
              query="GET /orgs/{org}/teams/{team}/members for developers, release-approvers, repo-admins",
              record_count=sum(len(v) for v in gh["teams"].values()), extracted_at=extracted_at)

    ops = sc.ops
    cap.write(P["backup_jobs"], ops["backup_jobs"], source="Backup console", query="Job history for the period",
              record_count=len(ops["backup_jobs"]), control_total=len(ops["backup_jobs"]),
              control_total_source="Backup console job-count summary", extracted_at=extracted_at)
    cap.write(P["backup_reviews"], ops["backup_reviews"], source="IT Operations daily checklist",
              query="Daily backup review sign-offs for the period", record_count=len(ops["backup_reviews"]),
              extracted_at=extracted_at)
    if sc.recert:
        rc = sc.recert
        cap.write(P["recert"], rc, source="Access recertification campaign records",
                  query=f"Campaign {rc['campaign']['campaign_id']}: items, decisions, sign-offs, revocations",
                  record_count=len(rc["items"]), extracted_at=extracted_at)
