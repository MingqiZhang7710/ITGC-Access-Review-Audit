"""Build the fictional company and the state of each in-scope system.

Everything is generated from one seed. The HR roster comes from Faker. Planted control
failures (terminated-but-enabled, orphans, dormant accounts, missing MFA, transfer residue,
SoD conflicts, unreviewed changes ...) are recorded in ``planted`` so that tests can check
that the audit analytics find exactly what was planted and nothing else.
"""
from __future__ import annotations

import copy
import random
import uuid
from datetime import date, datetime, time, timedelta, timezone

from faker import Faker

from .config import LabConfig, Window, iso

# --------------------------------------------------------------------------- org design

EXECUTIVES = [
    ("Chief Executive Officer", None),
    ("Chief Financial Officer", "Chief Executive Officer"),
    ("Chief Operating Officer", "Chief Executive Officer"),
    ("Chief Information Officer", "Chief Executive Officer"),
    ("General Counsel", "Chief Executive Officer"),
]

# department: (headcount incl. head, head title, reports-to exec, manager title, staff titles)
DEPARTMENTS = {
    "Finance & Accounting": (18, "Corporate Controller", "Chief Financial Officer", "Accounting Manager",
                             ["Staff Accountant", "AP Specialist", "Senior Accountant", "Financial Analyst",
                              "AR Specialist"]),
    "Procurement": (10, "Procurement Director", "Chief Financial Officer", "Purchasing Manager",
                    ["Buyer", "Procurement Analyst"]),
    "HR & Payroll": (8, "HR Director", "Chief Executive Officer", "Payroll Manager",
                     ["HR Generalist", "Payroll Specialist", "Recruiter"]),
    "IT Operations": (12, "IT Operations Manager", "Chief Information Officer", "Infrastructure Lead",
                      ["Systems Administrator", "Identity Administrator", "Service Desk Analyst",
                       "Network Engineer", "ERP Administrator"]),
    "Engineering": (30, "Director of Engineering", "Chief Information Officer", "Engineering Manager",
                    ["Software Engineer", "Senior Software Engineer", "QA Engineer", "DevOps Engineer"]),
    "Sales": (35, "VP Sales", "Chief Executive Officer", "Regional Sales Manager",
              ["Account Executive", "Sales Development Rep", "Sales Operations Analyst"]),
    "Operations & Logistics": (60, "VP Operations", "Chief Operating Officer", "Warehouse Manager",
                               ["Logistics Coordinator", "Warehouse Associate", "Dispatcher", "Fleet Supervisor",
                                "Inventory Analyst"]),
    "Customer Service": (22, "Customer Service Director", "Chief Operating Officer", "Customer Service Manager",
                         ["Customer Service Rep", "Claims Specialist"]),
}
EXEC_DEPT = "Executive"
LOCATIONS = ["Denver, CO", "Omaha, NE", "Kansas City, MO", "Remote"]

# ERP (Keycloak realm roles) granted by job title.
ERP_ROLES_BY_TITLE = {
    "Chief Executive Officer": ["readonly"],
    "Chief Financial Officer": ["readonly", "ap_payment_approve", "gl_journal_approve"],
    "Chief Operating Officer": ["readonly"],
    "Corporate Controller": ["readonly", "gl_journal_approve", "ap_payment_approve"],
    "Accounting Manager": ["readonly", "gl_journal_approve"],
    "Staff Accountant": ["readonly", "gl_journal_post"],
    "Senior Accountant": ["readonly", "gl_journal_post"],
    "AP Specialist": ["readonly", "ap_invoice_enter"],
    "AR Specialist": ["readonly"],
    "Financial Analyst": ["readonly"],
    "Procurement Director": ["readonly", "po_approve"],
    "Purchasing Manager": ["readonly", "po_approve"],
    "Buyer": ["readonly", "po_create"],
    "Procurement Analyst": ["readonly", "vendor_maintain"],
    "HR Director": ["readonly", "payroll_approve"],
    "Payroll Manager": ["readonly", "payroll_approve"],
    "Payroll Specialist": ["payroll_maintain"],
    "IT Operations Manager": ["erp_config_admin"],
    "ERP Administrator": ["erp_config_admin", "erp_user_admin"],
    "Identity Administrator": ["erp_user_admin"],
    "VP Operations": ["readonly"],
    "Warehouse Manager": ["readonly", "goods_receipt"],
    "Inventory Analyst": ["readonly", "goods_receipt"],
    "Logistics Coordinator": ["readonly"],
}
ERP_PRIVILEGED_ROLES = {"erp_user_admin", "erp_config_admin"}
ERP_ROLES = sorted({r for roles in ERP_ROLES_BY_TITLE.values() for r in roles})

# Entra ID privileged groups by job title.
ENTRA_PRIV_BY_TITLE = {
    "IT Operations Manager": ["GRP-PRIV-GlobalAdmins"],
    "Infrastructure Lead": ["GRP-PRIV-ServerAdmins"],
    "Identity Administrator": ["GRP-PRIV-UserAdmins"],
    "Systems Administrator": ["GRP-PRIV-ServerAdmins"],
}
ENTRA_PRIV_GROUPS = ["GRP-PRIV-GlobalAdmins", "GRP-PRIV-UserAdmins", "GRP-PRIV-ServerAdmins"]

SERVICE_ACCOUNTS = [
    # (system, account, owner title, purpose, privileged entitlement or None)
    ("entra", "svc-erp-integration", "ERP Administrator", "ERP to Entra provisioning connector", None),
    ("entra", "svc-backup", "Infrastructure Lead", "Nightly backup agent", "GRP-PRIV-ServerAdmins"),
    ("entra", "svc-hr-sync", "Identity Administrator", "HRIS to Entra inbound sync", None),
    ("keycloak", "svc-integration", "ERP Administrator", "ERP batch interface user", None),
]

GITHUB_REPO = "larkspur-freight/erp-integration-service"


# --------------------------------------------------------------------------- helpers

def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _at(d: date, hour: int = 9, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=timezone.utc)


def _business_days(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


class Scenario(dict):
    """A dict with attribute access for the top-level sections."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __deepcopy__(self, memo):
        return Scenario(copy.deepcopy(dict(self), memo))


# --------------------------------------------------------------------------- HR roster

def _build_roster(cfg: LabConfig, rng: random.Random, fake: Faker, as_of: date) -> list[dict]:
    used_emails: set[str] = set()
    next_id = [10001]

    def person(dept: str, title: str, manager_id: str | None, hire_min_days: int = 120,
               hire_max_days: int = 3650) -> dict:
        while True:
            first, last = fake.first_name(), fake.last_name()
            local = f"{first}.{last}".lower().replace("'", "")
            if local not in used_emails:
                used_emails.add(local)
                break
        emp = {
            "employee_id": f"E{next_id[0]}",
            "first_name": first,
            "last_name": last,
            "display_name": f"{first} {last}",
            "email": f"{local}@{cfg.domain}",
            "department": dept,
            "job_title": title,
            "manager_id": manager_id,
            "hire_date": as_of - timedelta(days=rng.randint(hire_min_days, hire_max_days)),
            "termination_date": None,
            "status": "Active",
            "employment_type": "Employee",
            "location": rng.choice(LOCATIONS),
            "prior_department": None,
            "prior_job_title": None,
            "transfer_date": None,
        }
        next_id[0] += 1
        return emp

    roster: list[dict] = []
    execs: dict[str, dict] = {}
    for title, boss in EXECUTIVES:
        emp = person(EXEC_DEPT, title, execs[boss]["employee_id"] if boss else None, 900)
        execs[title] = emp
        roster.append(emp)

    for dept, (n, head_title, exec_title, mgr_title, staff_titles) in DEPARTMENTS.items():
        head = person(dept, head_title, execs[exec_title]["employee_id"], 600)
        roster.append(head)
        n_mgr = 1 if n <= 12 else n // 10
        managers = [person(dept, mgr_title, head["employee_id"], 400) for _ in range(n_mgr)]
        roster.extend(managers)
        for i in range(n - 1 - n_mgr):
            # Cycle through titles so each one appears; then assign managers round-robin.
            title = staff_titles[i % len(staff_titles)]
            roster.append(person(dept, title, managers[i % n_mgr]["employee_id"]))

    # A few recent hires (accounts younger than the dormancy threshold).
    for emp in rng.sample([e for e in roster if e["department"] in ("Sales", "Customer Service")], 4):
        emp["hire_date"] = as_of - timedelta(days=rng.randint(10, 60))
    # Contractors in Engineering and IT.
    for emp in rng.sample([e for e in roster if e["job_title"] in ("Software Engineer", "QA Engineer",
                                                                     "Service Desk Analyst")], 5):
        emp["employment_type"] = "Contractor"
    return roster


def _add_terminations(roster: list[dict], cfg: LabConfig, rng: random.Random, fake: Faker,
                      as_of: date) -> dict[str, dict]:
    """Add 14 leavers (on top of 200 active). Returns them keyed by a planting label."""
    plan = [
        ("T_ITOPS_SYSADMIN", "IT Operations", "Systems Administrator"),
        ("T_FIN_AP", "Finance & Accounting", "AP Specialist"),
        ("T_FIN_STAFF", "Finance & Accounting", "Staff Accountant"),
        ("T_PROC_BUYER", "Procurement", "Buyer"),
        ("T_HR_PAYROLL", "HR & Payroll", "Payroll Specialist"),
        ("T_ENG_SE", "Engineering", "Software Engineer"),
        ("T_ENG_QA", "Engineering", "QA Engineer"),
        ("T_SALES_AE", "Sales", "Account Executive"),
        ("T_SALES_SDR", "Sales", "Sales Development Rep"),
        ("T_SALES_OPS", "Sales", "Sales Operations Analyst"),
        ("T_OPS_INV", "Operations & Logistics", "Inventory Analyst"),
        ("T_OPS_WH", "Operations & Logistics", "Warehouse Associate"),
        ("T_OPS_DISP", "Operations & Logistics", "Dispatcher"),
        ("T_CS_REP", "Customer Service", "Customer Service Rep"),
    ]
    used = {e["email"].split("@")[0] for e in roster}
    next_num = max(int(e["employee_id"][1:]) for e in roster) + 1
    leavers = {}
    for label, dept, title in plan:
        manager = next(e for e in roster if e["department"] == dept and e["job_title"] in (
            DEPARTMENTS[dept][3], DEPARTMENTS[dept][1]))
        while True:
            first, last = fake.first_name(), fake.last_name()
            local = f"{first}.{last}".lower().replace("'", "")
            if local not in used:
                used.add(local)
                break
        term = as_of - timedelta(days=rng.randint(20, 330))
        emp = {
            "employee_id": f"E{next_num}", "first_name": first, "last_name": last,
            "display_name": f"{first} {last}", "email": f"{local}@{cfg.domain}",
            "department": dept, "job_title": title, "manager_id": manager["employee_id"],
            "hire_date": term - timedelta(days=rng.randint(300, 2400)), "termination_date": term,
            "status": "Terminated", "employment_type": "Employee", "location": rng.choice(LOCATIONS),
            "prior_department": None, "prior_job_title": None, "transfer_date": None,
        }
        next_num += 1
        roster.append(emp)
        leavers[label] = emp
    # Leavers whose accounts stay enabled left before the last quarterly review extract (day -89),
    # so they are out of that review's population. The post-termination sign-in needs a recent leaver.
    for label in ("T_ITOPS_SYSADMIN", "T_FIN_AP", "T_OPS_INV", "T_PROC_BUYER"):
        leavers[label]["termination_date"] = as_of - timedelta(days=rng.randint(100, 330))
    leavers["T_SALES_AE"]["termination_date"] = as_of - timedelta(days=41)
    return leavers


def _add_transfers(roster: list[dict], rng: random.Random, as_of: date) -> dict[str, dict]:
    """Nine transfers; four of them will keep access from the old job (planted later)."""
    def pick(dept: str, title: str) -> dict:
        cands = [e for e in roster if e["department"] == dept and e["job_title"] == title
                 and e["status"] == "Active" and e["prior_department"] is None
                 and e["employment_type"] == "Employee"]
        return rng.choice(sorted(cands, key=lambda e: e["employee_id"]))

    moves = [
        # label, (from dept, from title), (to dept, to title), residual planted?
        ("X_AP_TO_SALES", ("Finance & Accounting", "AP Specialist"), ("Sales", "Sales Operations Analyst")),
        ("X_BUYER_TO_OPS", ("Procurement", "Buyer"), ("Operations & Logistics", "Inventory Analyst")),
        ("X_IDADMIN_TO_SALES", ("IT Operations", "Identity Administrator"), ("Sales", "Sales Operations Analyst")),
        ("X_PAYROLL_TO_FIN", ("HR & Payroll", "Payroll Specialist"), ("Finance & Accounting", "Staff Accountant")),
        ("X_CLEAN_1", ("Customer Service", "Customer Service Rep"), ("Sales", "Sales Development Rep")),
        ("X_CLEAN_2", ("Operations & Logistics", "Dispatcher"), ("Customer Service", "Claims Specialist")),
        ("X_CLEAN_3", ("Finance & Accounting", "Staff Accountant"), ("Procurement", "Procurement Analyst")),
        ("X_CLEAN_4", ("Sales", "Account Executive"), ("Customer Service", "Customer Service Manager")),
        ("X_CLEAN_5", ("Engineering", "QA Engineer"), ("IT Operations", "Service Desk Analyst")),
    ]
    out = {}
    for label, (fd, ft), (td, tt) in moves:
        emp = pick(fd, ft)
        new_mgr = next(e for e in roster if e["department"] == td and e["job_title"] == DEPARTMENTS[td][1])
        emp.update(prior_department=fd, prior_job_title=ft, department=td, job_title=tt,
                   manager_id=new_mgr["employee_id"],
                   transfer_date=as_of - timedelta(days=rng.randint(110, 220)))
        out[label] = emp
    return out


# --------------------------------------------------------------------------- systems

def _github_login(emp: dict) -> str:
    return f"{emp['first_name'][0]}{emp['last_name']}-lfc".lower().replace("'", "")


def build_scenario(cfg: LabConfig, window: Window | None = None) -> Scenario:
    """Build the baseline state of the company and its systems at ``window.as_of``."""
    window = window or cfg.baseline
    rng = random.Random(cfg.seed)
    fake = Faker("en_US")
    fake.seed_instance(cfg.seed)
    as_of_dt = window.as_of
    as_of = as_of_dt.date()

    roster = _build_roster(cfg, rng, fake, as_of)
    leavers = _add_terminations(roster, cfg, rng, fake, as_of)
    transfers = _add_transfers(roster, rng, as_of)
    by_id = {e["employee_id"]: e for e in roster}
    active = [e for e in roster if e["status"] != "Terminated"]

    # Two active employees on extended leave.
    on_leave = rng.sample(sorted([e for e in active if e["department"] in ("Operations & Logistics", "Sales")
                                  and e["prior_department"] is None and e["hire_date"] < as_of - timedelta(days=400)],
                                 key=lambda e: e["employee_id"]), 2)
    for e in on_leave:
        e["status"] = "Leave"

    planted: dict[str, list] = {k: [] for k in (
        "entra_terminated_enabled", "entra_post_termination_signin", "keycloak_terminated_enabled",
        "entra_orphans", "keycloak_orphans", "entra_dormant", "keycloak_dormant",
        "entra_priv_unauthorized", "keycloak_priv_unauthorized", "entra_priv_no_mfa", "keycloak_priv_no_mfa",
        "transfer_residual", "sod_conflicts", "recert_late", "recert_incomplete", "recert_not_actioned",
        "recert_population_gaps")}

    # ------------------------------------------------------------------ Entra ID
    entra_users, groups, auth = [], {g: [] for g in ENTRA_PRIV_GROUPS}, {}
    entra_by_emp: dict[str, dict] = {}

    def recent_signin() -> datetime:
        return as_of_dt - timedelta(days=rng.randint(0, 20), hours=rng.randint(0, 20), minutes=rng.randint(0, 59))

    for emp in sorted(roster, key=lambda e: e["employee_id"]):
        created = _at(emp["hire_date"] - timedelta(days=3), 14)
        user = {
            "id": _uuid(rng),
            "userPrincipalName": emp["email"],
            "displayName": emp["display_name"],
            "mail": emp["email"],
            "accountEnabled": emp["status"] != "Terminated",
            "employeeId": emp["employee_id"],
            "department": emp["department"],
            "jobTitle": emp["job_title"],
            "userType": "Member",
            "createdDateTime": iso(created),
            "signInActivity": {"lastSuccessfulSignInDateTime": None},
        }
        if emp["status"] == "Terminated":
            last = _at(emp["termination_date"] - timedelta(days=rng.randint(0, 3)), 16)
        elif emp["hire_date"] > as_of - timedelta(days=3):
            last = None
        else:
            last = recent_signin()
        user["signInActivity"]["lastSuccessfulSignInDateTime"] = iso(last)
        entra_users.append(user)
        entra_by_emp[emp["employee_id"]] = user
        auth[user["id"]] = ["password", "microsoftAuthenticator"]
        if emp["status"] != "Terminated":
            for g in ENTRA_PRIV_BY_TITLE.get(emp["job_title"], []):
                groups[g].append(user["id"])

    # Service accounts (registered).
    svc_register = []
    for system, account, owner_title, purpose, priv in SERVICE_ACCOUNTS:
        owner = next(e for e in active if e["job_title"] == owner_title)
        svc_register.append({"system": system, "account": account, "owner_employee_id": owner["employee_id"],
                             "purpose": purpose, "approved_on": (as_of - timedelta(days=500)).isoformat(),
                             "interactive": "No"})
        if system == "entra":
            u = {"id": _uuid(rng), "userPrincipalName": f"{account}@{cfg.domain}", "displayName": account,
                 "mail": None, "accountEnabled": True, "employeeId": None, "department": None, "jobTitle": None,
                 "userType": "Member", "createdDateTime": iso(as_of_dt - timedelta(days=900)),
                 "signInActivity": {"lastSuccessfulSignInDateTime": iso(as_of_dt - timedelta(hours=6))}}
            entra_users.append(u)
            auth[u["id"]] = ["password"]
            if priv:
                groups[priv].append(u["id"])

    # Planted: terminated but still enabled (5); one signs in after leaving.
    for label in ("T_ITOPS_SYSADMIN", "T_FIN_AP", "T_ENG_SE", "T_SALES_AE", "T_OPS_INV"):
        u = entra_by_emp[leavers[label]["employee_id"]]
        u["accountEnabled"] = True
        planted["entra_terminated_enabled"].append(u["userPrincipalName"])
    u = entra_by_emp[leavers["T_SALES_AE"]["employee_id"]]
    u["signInActivity"]["lastSuccessfulSignInDateTime"] = iso(
        _at(leavers["T_SALES_AE"]["termination_date"] + timedelta(days=12), 22, 14))
    planted["entra_post_termination_signin"].append(u["userPrincipalName"])
    # The terminated sysadmin still sits in a privileged group.
    groups["GRP-PRIV-ServerAdmins"].append(entra_by_emp[leavers["T_ITOPS_SYSADMIN"]["employee_id"]]["id"])
    planted["entra_priv_unauthorized"].append(entra_by_emp[leavers["T_ITOPS_SYSADMIN"]["employee_id"]]["userPrincipalName"])

    # Planted: orphan accounts (no HR record, not registered).
    for local, created_days, last_days in (("test.admin", 700, 300), ("svc-legacy-ftp", 1500, 2),
                                           ("j.walsh.consultant", 260, 15)):
        u = {"id": _uuid(rng), "userPrincipalName": f"{local}@{cfg.domain}", "displayName": local,
             "mail": None, "accountEnabled": True, "employeeId": None, "department": None, "jobTitle": None,
             "userType": "Member", "createdDateTime": iso(as_of_dt - timedelta(days=created_days)),
             "signInActivity": {"lastSuccessfulSignInDateTime": iso(as_of_dt - timedelta(days=last_days))}}
        entra_users.append(u)
        auth[u["id"]] = ["password"]
        planted["entra_orphans"].append(u["userPrincipalName"])
    test_admin = next(u for u in entra_users if u["userPrincipalName"].startswith("test.admin@"))
    groups["GRP-PRIV-GlobalAdmins"].append(test_admin["id"])
    planted["entra_priv_unauthorized"].append(test_admin["userPrincipalName"])
    planted["entra_priv_no_mfa"].append(test_admin["userPrincipalName"])

    # Planted: dormant (two on leave, three others, one never signed in).
    dormant_pool = sorted([e for e in active if e not in on_leave and e["prior_department"] is None
                           and e["department"] in ("Sales", "Operations & Logistics", "Customer Service")
                           and e["hire_date"] < as_of - timedelta(days=400)], key=lambda e: e["employee_id"])
    dormant_emps = on_leave + rng.sample(dormant_pool, 3)
    for emp in dormant_emps:
        u = entra_by_emp[emp["employee_id"]]
        u["signInActivity"]["lastSuccessfulSignInDateTime"] = iso(as_of_dt - timedelta(days=rng.randint(95, 260)))
        planted["entra_dormant"].append(u["userPrincipalName"])
    never = rng.choice(sorted([e for e in dormant_pool if e not in dormant_emps], key=lambda e: e["employee_id"]))
    u = entra_by_emp[never["employee_id"]]
    u["signInActivity"]["lastSuccessfulSignInDateTime"] = None
    planted["entra_dormant"].append(u["userPrincipalName"])

    # Planted: unauthorized privileged access (a DevOps engineer; a transferred identity admin).
    devops = rng.choice(sorted([e for e in active if e["job_title"] == "DevOps Engineer"], key=lambda e: e["employee_id"]))
    groups["GRP-PRIV-ServerAdmins"].append(entra_by_emp[devops["employee_id"]]["id"])
    groups["GRP-PRIV-UserAdmins"].append(entra_by_emp[transfers["X_IDADMIN_TO_SALES"]["employee_id"]]["id"])
    planted["entra_priv_unauthorized"] += [entra_by_emp[devops["employee_id"]]["userPrincipalName"],
                                           entra_by_emp[transfers["X_IDADMIN_TO_SALES"]["employee_id"]]["userPrincipalName"]]

    # Planted: privileged humans without MFA (two legitimate admins + the DevOps engineer).
    legit_admins = sorted([e for e in active if e["job_title"] in ("Systems Administrator", "Infrastructure Lead")],
                          key=lambda e: e["employee_id"])
    for emp in rng.sample(legit_admins, 2) + [devops]:
        u = entra_by_emp[emp["employee_id"]]
        auth[u["id"]] = ["password"]
        planted["entra_priv_no_mfa"].append(u["userPrincipalName"])
    # Everyone else (non-privileged) keeps the default; a handful of staff without MFA are out of scope.
    for emp in rng.sample(sorted([e for e in active if e["department"] == "Operations & Logistics"],
                                 key=lambda e: e["employee_id"]), 6):
        auth[entra_by_emp[emp["employee_id"]]["id"]] = ["password"]

    # ------------------------------------------------------------------ Keycloak ERP realm
    kc_users, kc_roles, kc_creds, kc_actions = [], {}, {}, {}
    kc_by_emp: dict[str, dict] = {}

    def kc_user(username: str, emp: dict | None, enabled: bool, created: datetime, last: datetime | None) -> dict:
        attrs = {"last_login_at": [iso(last)] if last else []}
        if emp:
            attrs["employee_id"] = [emp["employee_id"]]
            attrs["department"] = [emp["department"]]
        u = {"id": _uuid(rng), "username": username,
             "email": emp["email"] if emp else None,
             "firstName": emp["first_name"] if emp else None, "lastName": emp["last_name"] if emp else None,
             "enabled": enabled, "createdTimestamp": int(created.timestamp() * 1000), "attributes": attrs,
             "requiredActions": []}
        kc_users.append(u)
        kc_creds[username] = ["password"]
        return u

    for emp in sorted(roster, key=lambda e: e["employee_id"]):
        title = emp["prior_job_title"] if emp["prior_department"] else emp["job_title"]
        roles_now = list(ERP_ROLES_BY_TITLE.get(emp["job_title"], []))
        roles_old = list(ERP_ROLES_BY_TITLE.get(title, [])) if emp["prior_department"] else []
        if not roles_now and not roles_old:
            continue
        username = emp["email"].split("@")[0]
        created = _at(emp["hire_date"], 15)
        if emp["status"] == "Terminated":
            last = _at(emp["termination_date"] - timedelta(days=rng.randint(1, 5)), 11)
        else:
            last = as_of_dt - timedelta(days=rng.randint(0, 25), hours=rng.randint(0, 8))
        u = kc_user(username, emp, emp["status"] != "Terminated", created, last)
        kc_by_emp[emp["employee_id"]] = u
        kc_roles[username] = sorted(set(roles_now))       # clean transfer: old roles removed
        if set(roles_now) & ERP_PRIVILEGED_ROLES:
            kc_creds[username].append("otp")

    for system, account, *_ in SERVICE_ACCOUNTS:
        if system == "keycloak":
            kc_user(account, None, True, as_of_dt - timedelta(days=800), as_of_dt - timedelta(hours=3))
            kc_roles[account] = ["readonly", "ap_invoice_enter"]

    # Planted: terminated but enabled in the ERP (two also enabled in Entra; one only in the ERP).
    for label in ("T_FIN_AP", "T_OPS_INV", "T_PROC_BUYER"):
        u = kc_by_emp[leavers[label]["employee_id"]]
        u["enabled"] = True
        planted["keycloak_terminated_enabled"].append(u["username"])

    # Planted: ERP orphans.
    for username, roles in (("erp.test", ["readonly", "ap_invoice_enter", "ap_payment_approve"]),
                            ("vendor.temp", ["readonly", "vendor_maintain"])):
        kc_user(username, None, True, as_of_dt - timedelta(days=420), as_of_dt - timedelta(days=33))
        kc_roles[username] = roles
        planted["keycloak_orphans"].append(username)
    planted["sod_conflicts"].append(("erp.test", "SOD-02"))

    # Planted: ERP dormant accounts (active workers).
    kc_pool = sorted([emp for emp in active if emp["employee_id"] in kc_by_emp and emp["prior_department"] is None
                      and emp["job_title"] not in ("ERP Administrator", "IT Operations Manager", "Payroll Manager")
                      and emp["hire_date"] < as_of - timedelta(days=200)], key=lambda e: e["employee_id"])
    for emp in rng.sample(kc_pool, 4):
        u = kc_by_emp[emp["employee_id"]]
        u["attributes"]["last_login_at"] = [iso(as_of_dt - timedelta(days=rng.randint(120, 300)))]
        planted["keycloak_dormant"].append(u["username"])

    # Planted: transfer residue (4 of 9 transfers keep their old access).
    def grant(emp: dict, *roles: str) -> str:
        username = kc_by_emp[emp["employee_id"]]["username"]
        kc_roles[username] = sorted(set(kc_roles[username]) | set(roles))
        return username

    x = transfers
    planted["transfer_residual"] += [
        (grant(x["X_AP_TO_SALES"], "ap_invoice_enter"), "ap_invoice_enter"),
        (grant(x["X_BUYER_TO_OPS"], "po_create"), "po_create"),
        (grant(x["X_IDADMIN_TO_SALES"], "erp_user_admin"), "erp_user_admin"),
        (grant(x["X_PAYROLL_TO_FIN"], "payroll_maintain"), "payroll_maintain"),
        (entra_by_emp[x["X_IDADMIN_TO_SALES"]["employee_id"]]["userPrincipalName"], "GRP-PRIV-UserAdmins"),
    ]
    # The ex-identity admin holds an ERP admin role without being on the register or enrolling OTP.
    planted["keycloak_priv_unauthorized"].append(kc_by_emp[x["X_IDADMIN_TO_SALES"]["employee_id"]]["username"])
    planted["keycloak_priv_no_mfa"].append(kc_by_emp[x["X_IDADMIN_TO_SALES"]["employee_id"]]["username"])

    # Planted: SoD conflicts in the ERP.
    def pick_title(title: str, exclude: set[str]) -> dict:
        cands = sorted([e for e in active if e["job_title"] == title and e["prior_department"] is None
                        and e["employee_id"] in kc_by_emp and kc_by_emp[e["employee_id"]]["username"] not in exclude],
                       key=lambda e: e["employee_id"])
        return rng.choice(cands)

    taken = {u for u in planted["keycloak_dormant"]}
    sod = planted["sod_conflicts"]
    e1 = pick_title("Procurement Analyst", taken); sod.append((grant(e1, "ap_payment_approve"), "SOD-01"))
    e2 = pick_title("AP Specialist", taken); sod.append((grant(e2, "ap_payment_approve"), "SOD-02"))
    e3 = pick_title("Senior Accountant", taken); sod.append((grant(e3, "gl_journal_approve"), "SOD-03"))
    payroll_mgr = next(e for e in active if e["job_title"] == "Payroll Manager")
    sod.append((grant(payroll_mgr, "payroll_maintain"), "SOD-04"))
    e5 = pick_title("Buyer", taken); sod.append((grant(e5, "po_approve"), "SOD-05"))
    sod.append((kc_by_emp[x["X_BUYER_TO_OPS"]["employee_id"]]["username"], "SOD-06"))   # born from the transfer
    e7 = pick_title("Senior Accountant", taken | {kc_by_emp[e3["employee_id"]]["username"]})
    sod.append((grant(e7, "erp_user_admin"), "SOD-07"))
    planted["keycloak_priv_unauthorized"].append(kc_by_emp[e7["employee_id"]]["username"])
    planted["keycloak_priv_no_mfa"].append(kc_by_emp[e7["employee_id"]]["username"])
    # Finally, one legitimate ERP administrator never enrolled OTP.
    erp_admin = next(e for e in active if e["job_title"] == "ERP Administrator")
    kc_creds[kc_by_emp[erp_admin["employee_id"]]["username"]] = ["password"]
    planted["keycloak_priv_no_mfa"].append(kc_by_emp[erp_admin["employee_id"]]["username"])

    # ------------------------------------------------------------------ GitHub identities and teams
    eng = sorted([e for e in active if e["department"] == "Engineering"], key=lambda e: e["employee_id"])
    for e in eng:
        e["github_login"] = _github_login(e)
    itops_mgr = next(e for e in active if e["job_title"] == "IT Operations Manager")
    itops_mgr["github_login"] = _github_login(itops_mgr)
    devs = [e for e in eng if e["job_title"] not in ("Director of Engineering", "Engineering Manager")]
    approvers = [e for e in eng if e["job_title"] in ("Engineering Manager",)] + \
        [e for e in eng if e["job_title"] == "Senior Software Engineer"][:3]
    rogue_admin = [e for e in eng if e["job_title"] == "Senior Software Engineer"][-1]
    teams = {
        "developers": sorted(e["github_login"] for e in devs),
        "release-approvers": sorted(e["github_login"] for e in approvers),
        "repo-admins": sorted([itops_mgr["github_login"], rogue_admin["github_login"]]),
    }
    sod.append((rogue_admin["github_login"], "SOD-08"))
    identity_map = [{"system": "github", "account": e["github_login"], "employee_id": e["employee_id"]}
                    for e in roster if e.get("github_login")]

    # ------------------------------------------------------------------ reference data
    priv_register = []
    for emp in active:
        if emp["prior_department"] == "IT Operations":
            continue
        for g in ENTRA_PRIV_BY_TITLE.get(emp["job_title"], []):
            priv_register.append({"system": "entra", "entitlement": g, "employee_id": emp["employee_id"],
                                  "account": entra_by_emp[emp["employee_id"]]["userPrincipalName"],
                                  "approved_by": "Chief Information Officer",
                                  "approved_on": max(emp["hire_date"], as_of - timedelta(days=700)).isoformat()})
        for r in ERP_ROLES_BY_TITLE.get(emp["job_title"], []):
            if r in ERP_PRIVILEGED_ROLES:
                priv_register.append({"system": "keycloak", "entitlement": r, "employee_id": emp["employee_id"],
                                      "account": kc_by_emp[emp["employee_id"]]["username"],
                                      "approved_by": "Chief Information Officer",
                                      "approved_on": max(emp["hire_date"], as_of - timedelta(days=700)).isoformat()})
    priv_register.append({"system": "entra", "entitlement": "GRP-PRIV-ServerAdmins", "employee_id": None,
                          "account": f"svc-backup@{cfg.domain}", "approved_by": "Chief Information Officer",
                          "approved_on": (as_of - timedelta(days=500)).isoformat()})

    role_matrix = {}
    for title, roles in ERP_ROLES_BY_TITLE.items():
        dept = EXEC_DEPT if title in dict(EXECUTIVES) else next(d for d, v in DEPARTMENTS.items()
                                                               if title in (v[1], v[3], *v[4]))
        role_matrix.setdefault(dept, set()).update(roles)
    for title, gs in ENTRA_PRIV_BY_TITLE.items():
        role_matrix.setdefault("IT Operations", set()).update(gs)
    role_matrix = {d: sorted(r) for d, r in sorted(role_matrix.items())}

    sc = Scenario(
        meta={"company": cfg.company["name"], "seed": cfg.seed, "as_of": iso(as_of_dt),
              "period_start": window.start.isoformat(), "period_end": window.end.isoformat(),
              "window": window.label, "github_repo": GITHUB_REPO},
        hr=roster,
        entra={"users": entra_users, "groups": groups, "auth_methods": auth},
        keycloak={"users": kc_users, "role_mappings": kc_roles, "credentials": kc_creds,
                  "required_actions": kc_actions, "realm": "larkspur-erp"},
        reference={"service_accounts": svc_register, "privileged_register": priv_register,
                   "role_matrix": role_matrix, "identity_map": identity_map, "sod_mitigations": []},
        planted=planted,
        github={"teams": teams},
        ops={},
        recert={},
    )
    sc["github"].update(_build_changes(cfg, rng, window, devs, approvers, rogue_admin, planted_out=planted))
    sc["ops"] = _build_backups(rng, window, active, planted_ok=True)
    sc["recert"] = _build_recert(sc, rng, window, transfers)
    return sc


# --------------------------------------------------------------------------- change management

def _build_changes(cfg: LabConfig, rng: random.Random, window: Window, devs: list[dict],
                   approvers: list[dict], rogue_admin: dict, *, planted_out: dict,
                   compliant: bool = False, start_number: int = 1, start_ticket: int = 1000,
                   protection: dict | None = None) -> dict:
    """Merged pull requests, commits on main, tickets and branch protection for one window."""
    prefix = cfg.company["ticket_prefix"]
    days = _business_days(window.start, window.end) or [window.end]
    n_prs = max(1, len(days) * 8 // 3)  # ~2.7 merges per business day
    planted = {"no_independent_approval": [], "stale_approval": [], "ci_failed": [], "missing_ticket": [],
               "ticket_not_approved": [], "direct_pushes": []}
    if not compliant:
        idx = rng.sample(range(n_prs), 17)
        planted_idx = {"no_independent_approval": idx[0:4], "stale_approval": idx[4:6], "ci_failed": idx[6:9],
                       "missing_ticket": idx[9:15], "ticket_not_approved": idx[15:17]}
    else:
        planted_idx = {k: [] for k in ("no_independent_approval", "stale_approval", "ci_failed",
                                       "missing_ticket", "ticket_not_approved")}
    flags = {i: k for k, v in planted_idx.items() for i in v}

    pulls, tickets, commits = [], [], []
    verbs = ["Fix", "Add", "Refactor", "Update", "Harden", "Optimize"]
    things = ["invoice export mapping", "carrier rate lookup", "EDI 214 parser", "payment batch retry",
              "vendor sync job", "GL posting adapter", "shipment status webhook", "fuel surcharge calc",
              "PO approval callback", "currency rounding", "audit log fields", "SFTP key rotation"]
    approver_logins = [a["github_login"] for a in approvers]
    for i in range(n_prs):
        number = start_number + i
        author = rng.choice(devs)
        day = days[min(i * len(days) // n_prs, len(days) - 1)]
        opened = _at(day, rng.randint(9, 15), rng.randint(0, 59))
        merged = opened + timedelta(hours=rng.randint(2, 30))
        if merged.date() > window.end:
            merged = _at(window.end, 17)
        key = f"{prefix}-{start_ticket + i}"
        ticket_ok_at = opened - timedelta(days=rng.randint(1, 6))
        ticket = {"key": key, "title": f"{rng.choice(verbs)} {rng.choice(things)}", "status": "Approved",
                  "approved_at": iso(ticket_ok_at), "created_at": iso(ticket_ok_at - timedelta(days=2)),
                  "approver": "Change Advisory Board"}
        head = f"{rng.getrandbits(160):040x}"
        first_commit = f"{rng.getrandbits(160):040x}"
        reviewer = rng.choice([a for a in approver_logins if a != author["github_login"]])
        reviews = [{"user": {"login": reviewer}, "state": "APPROVED", "commit_id": head,
                    "submitted_at": iso(merged - timedelta(minutes=rng.randint(10, 90)))}]
        merged_by = rng.choice([reviewer, author["github_login"]])
        ci = "success"
        title = f"{key}: {ticket['title']}"
        body = f"Implements {key}.\n\nTested locally and in CI."
        flag = flags.get(i)
        if flag == "no_independent_approval":
            reviews = [{"user": {"login": author["github_login"]}, "state": "COMMENTED", "commit_id": head,
                        "submitted_at": iso(merged - timedelta(minutes=20))}]
            merged_by = author["github_login"]
        elif flag == "stale_approval":
            reviews[0]["commit_id"] = first_commit
        elif flag == "ci_failed":
            ci = "failure"
        elif flag == "missing_ticket":
            title = f"{ticket['title']} (hotfix)"
            body = "Urgent fix requested in chat."
            ticket = None
        elif flag == "ticket_not_approved":
            ticket["status"] = "Open"
            ticket["approved_at"] = None
        if flag:
            planted[flag].append(number)
        if ticket:
            tickets.append(ticket)
        pr = {"number": number, "title": title, "body": body, "user": {"login": author["github_login"]},
              "created_at": iso(opened), "merged_at": iso(merged), "merged_by": {"login": merged_by},
              "base": {"ref": "main"}, "head": {"ref": f"feature/{key.lower()}", "sha": head},
              "merge_commit_sha": f"{rng.getrandbits(160):040x}", "commits": [first_commit, head],
              "reviews": reviews,
              "check_runs": [{"name": "test", "head_sha": head, "status": "completed", "conclusion": ci,
                              "completed_at": iso(merged - timedelta(minutes=30))}]}
        pulls.append(pr)
        commits.append({"sha": pr["merge_commit_sha"], "author": {"login": merged_by},
                        "commit": {"message": f"Merge pull request #{number}", "committer": {"date": pr["merged_at"]}},
                        "pulls": [number]})
    if not compliant:
        for j, day in enumerate(rng.sample(days, 4)):
            sha = f"{rng.getrandbits(160):040x}"
            commits.append({"sha": sha, "author": {"login": rogue_admin["github_login"]},
                            "commit": {"message": rng.choice(["quick config fix", "bump timeout",
                                                              "hotfix prod rate table", "revert flaky change"]),
                                       "committer": {"date": iso(_at(day, 19, 5 + j))}},
                            "pulls": []})
            planted["direct_pushes"].append(sha)
    commits.sort(key=lambda c: c["commit"]["committer"]["date"])
    for k, v in planted.items():
        planted_out.setdefault(f"change_{k}", []).extend(v)
    return {"repo": GITHUB_REPO, "pulls": pulls, "main_commits": commits, "tickets": tickets,
            "branch_protection": protection, "period_start": window.start.isoformat(),
            "period_end": window.end.isoformat()}


# --------------------------------------------------------------------------- operations

def _build_backups(rng: random.Random, window: Window, active: list[dict], *, planted_ok: bool) -> dict:
    """Daily backup jobs and the daily review sign-off. Failures are rerun within 24 hours."""
    reviewers = sorted([e for e in active if e["job_title"] in ("Infrastructure Lead", "Systems Administrator")],
                       key=lambda e: e["employee_id"])
    jobs, reviews = [], []
    d = window.start
    n_fail = 0
    n_days = (window.end - window.start).days + 1
    fail_days = set(rng.sample(range(n_days), min(4, n_days)))
    k = 0
    while d <= window.end:
        for system in ("ERP-DB", "HR-DB", "FILESRV"):
            start = _at(d, 1, {"ERP-DB": 0, "HR-DB": 20, "FILESRV": 40}[system])
            status = "Success"
            if k in fail_days and system == "ERP-DB":
                status = "Failed"
            job = {"job_id": f"BKP-{d:%Y%m%d}-{system}", "system": system, "scheduled_for": d.isoformat(),
                   "started_at": iso(start), "ended_at": iso(start + timedelta(minutes=rng.randint(12, 55))),
                   "status": status, "rerun_of": None, "ticket": None}
            jobs.append(job)
            if status == "Failed":
                n_fail += 1
                rerun_at = start + timedelta(hours=rng.randint(5, 14))
                job["ticket"] = f"INC-{4000 + n_fail}"
                jobs.append({"job_id": job["job_id"] + "-R1", "system": system, "scheduled_for": d.isoformat(),
                             "started_at": iso(rerun_at), "ended_at": iso(rerun_at + timedelta(minutes=40)),
                             "status": "Success", "rerun_of": job["job_id"], "ticket": job["ticket"]})
        reviewer = reviewers[k % len(reviewers)]
        reviews.append({"date": d.isoformat(), "reviewer_employee_id": reviewer["employee_id"],
                        "reviewed_at": iso(_at(d, 8, rng.randint(5, 55)))})
        d += timedelta(days=1)
        k += 1
    return {"backup_jobs": jobs, "backup_reviews": reviews}


# --------------------------------------------------------------------------- access recertification

def _build_recert(sc: Scenario, rng: random.Random, window: Window, transfers: dict) -> dict:
    """The quarterly access review performed during the baseline quarter (with planted failures)."""
    as_of = window.as_of
    extract_at = as_of - timedelta(days=89)
    launched = extract_at + timedelta(days=3)
    due = launched + timedelta(days=14)
    hr = {e["employee_id"]: e for e in sc.hr}
    cfo = next(e for e in sc.hr if e["job_title"] == "Chief Financial Officer")["employee_id"]
    items = []
    kc_users = {u["username"]: u for u in sc.keycloak["users"]}
    for username, roles in sorted(sc.keycloak["role_mappings"].items()):
        u = kc_users[username]
        emp_id = (u["attributes"].get("employee_id") or [None])[0]
        if not emp_id or not u["enabled"]:
            continue            # planted gap: the campaign extract silently drops accounts without employee_id
        emp = hr[emp_id]
        if emp["status"] == "Terminated" or emp["hire_date"] > extract_at.date():
            continue
        for r in roles:
            items.append({"system": "keycloak", "account": username, "employee_id": emp_id, "entitlement": r,
                          "reviewer_employee_id": emp["manager_id"] or cfo})
    entra = {u["id"]: u for u in sc.entra["users"]}
    for g, members in sorted(sc.entra["groups"].items()):
        for uid in members:
            u = entra[uid]
            emp_id = u["employeeId"]
            if not emp_id or hr[emp_id]["status"] == "Terminated":
                continue
            items.append({"system": "entra", "account": u["userPrincipalName"], "employee_id": emp_id,
                          "entitlement": g, "reviewer_employee_id": hr[emp_id]["manager_id"] or cfo})
    # One entitlement that existed at extract time and was correctly revoked afterwards.
    wh_mgr = sorted([e for e in sc.hr if e["job_title"] == "Warehouse Manager" and e["status"] == "Active"],
                    key=lambda e: e["employee_id"])[0]
    wh_user = wh_mgr["email"].split("@")[0]
    items.append({"system": "keycloak", "account": wh_user, "employee_id": wh_mgr["employee_id"],
                  "entitlement": "po_approve", "reviewer_employee_id": wh_mgr["manager_id"]})

    revoke = {
        (transfers["X_BUYER_TO_OPS"]["email"].split("@")[0], "po_create"): False,      # decided, never actioned
        (transfers["X_AP_TO_SALES"]["email"].split("@")[0], "ap_invoice_enter"): False,  # decided, never actioned
        (wh_user, "po_approve"): True,                                                 # decided and actioned
    }
    reviewers = sorted({i["reviewer_employee_id"] for i in items})
    late = rng.sample([r for r in reviewers if r != hr[transfers["X_BUYER_TO_OPS"]["employee_id"]]["manager_id"]], 2)
    incomplete = rng.choice([r for r in reviewers if r not in late
                             and r not in {i["reviewer_employee_id"] for i in items if (i["account"], i["entitlement"]) in revoke}])
    signoffs, decisions = [], []
    for n, item in enumerate(items, 1):
        item["item_id"] = f"UAR-Q-{n:04d}"
        rid = item["reviewer_employee_id"]
        if rid == incomplete:
            item.update(decision="Pending", decided_at=None)
            continue
        signed = due + timedelta(days=9 if rid in late else -rng.randint(1, 6))
        decision = "Revoke" if (item["account"], item["entitlement"]) in revoke else "Keep"
        item.update(decision=decision, decided_at=iso(signed - timedelta(hours=2)))
    for rid in reviewers:
        if rid == incomplete:
            continue
        rid_items = [i for i in items if i["reviewer_employee_id"] == rid]
        signoffs.append({"reviewer_employee_id": rid, "signed_at": max(i["decided_at"] for i in rid_items)})
    # Revocation actions logged by IT.
    actions = []
    for (acct, ent), done in revoke.items():
        if done:
            item = next(i for i in items if i["account"] == acct and i["entitlement"] == ent)
            actions.append({"item_id": item["item_id"], "account": acct, "entitlement": ent,
                            "removed_at": iso(datetime.fromisoformat(item["decided_at"].replace("Z", "+00:00")) + timedelta(days=2))})
    sc.planted["recert_late"].extend(sorted(late))
    sc.planted["recert_incomplete"].append(incomplete)
    sc.planted["recert_not_actioned"].extend(sorted(f"{a}:{e}" for (a, e), done in revoke.items() if not done))
    # The campaign extract dropped every account without an employee ID: orphans and service accounts.
    sc.planted["recert_population_gaps"].extend(sorted(
        sc.planted["keycloak_orphans"] + ["svc-integration"] +
        [u for u in sc.planted["entra_orphans"] if u.startswith("test.admin@")] +
        [f"svc-backup@{sc.entra['users'][0]['userPrincipalName'].split('@')[1]}"]))
    return {"campaign": {"campaign_id": f"UAR-{extract_at:%Y}Q{(extract_at.month - 1) // 3 + 1}",
                         "extract_at": iso(extract_at), "launched_at": iso(launched), "due_at": iso(due),
                         "scope": "Keycloak ERP realm roles; Entra ID privileged groups",
                         "performed_by": "IT Operations"},
            "items": items, "signoffs": signoffs, "revocations": actions}


# --------------------------------------------------------------------------- retest window

def build_retest_world(cfg: LabConfig, baseline: Scenario, remediated: Scenario) -> Scenario:
    """Activity in the retest window after remediation: new changes under branch protection,
    new joiners and leavers handled on time, a new quarterly review and daily backups."""
    window = cfg.retest
    rng = random.Random(cfg.seed + 1)
    fake = Faker("en_US")
    fake.seed_instance(cfg.seed + 1)
    sc = copy.deepcopy(remediated)
    sc["meta"] = dict(sc.meta, as_of=iso(window.as_of), period_start=window.start.isoformat(),
                      period_end=window.end.isoformat(), window="retest")
    as_of_dt = window.as_of

    # Everyone active keeps signing in; dates move forward with the clock.
    hr = {e["employee_id"]: e for e in sc.hr}
    for u in sc.entra["users"]:
        emp = hr.get(u["employeeId"] or "")
        if u["accountEnabled"] and (emp is None or emp["status"] == "Active"):
            u["signInActivity"]["lastSuccessfulSignInDateTime"] = iso(as_of_dt - timedelta(days=rng.randint(0, 15)))
    for u in sc.keycloak["users"]:
        emp = hr.get((u["attributes"].get("employee_id") or [""])[0])
        if u["enabled"] and (emp is None or emp["status"] == "Active"):
            u["attributes"]["last_login_at"] = [iso(as_of_dt - timedelta(days=rng.randint(0, 20)))]

    # Three leavers in the window, disabled on time in both systems.
    kc_by_emp = {(u["attributes"].get("employee_id") or [None])[0]: u for u in sc.keycloak["users"]}
    entra_by_emp = {u["employeeId"]: u for u in sc.entra["users"] if u["employeeId"]}
    candidates = sorted([e for e in sc.hr if e["status"] == "Active" and e["department"] in
                         ("Sales", "Operations & Logistics", "Finance & Accounting")
                         and e["job_title"] not in [v[1] for v in DEPARTMENTS.values()]
                         and e["job_title"] not in [v[3] for v in DEPARTMENTS.values()]
                         and not _is_planted_person(e, baseline)], key=lambda e: e["employee_id"])
    for emp in rng.sample(candidates, 3):
        emp["status"] = "Terminated"
        emp["termination_date"] = min(window.start + timedelta(days=rng.randint(3, 40)), window.end)
        entra_by_emp[emp["employee_id"]]["accountEnabled"] = False
        entra_by_emp[emp["employee_id"]]["signInActivity"]["lastSuccessfulSignInDateTime"] = iso(
            _at(emp["termination_date"], 15))
        if emp["employee_id"] in kc_by_emp:
            kc_by_emp[emp["employee_id"]]["enabled"] = False
            kc_by_emp[emp["employee_id"]]["attributes"]["last_login_at"] = [iso(_at(emp["termination_date"], 11))]
        for g in sc.entra["groups"].values():
            if entra_by_emp[emp["employee_id"]]["id"] in g:
                g.remove(entra_by_emp[emp["employee_id"]]["id"])

    # Changes in the window happen under branch protection; nothing is planted.
    eng = [e for e in sc.hr if e.get("github_login") and e["department"] == "Engineering" and e["status"] == "Active"]
    devs = [e for e in eng if e["github_login"] in sc.github["teams"]["developers"]]
    approvers = [e for e in eng if e["github_login"] in sc.github["teams"]["release-approvers"]]
    last_pr = max(p["number"] for p in baseline.github["pulls"])
    last_ticket = max(int(t["key"].split("-")[1]) for t in baseline.github["tickets"])
    changes = _build_changes(cfg, rng, window, devs, approvers, devs[0], planted_out={}, compliant=True,
                             start_number=last_pr + 40, start_ticket=last_ticket + 40,
                             protection=sc.github.get("branch_protection"))
    for pr in changes["pulls"]:
        if pr["merged_by"]["login"] == pr["user"]["login"]:
            pr["merged_by"]["login"] = pr["reviews"][0]["user"]["login"]
    sc["github"] = dict(sc.github, **{k: v for k, v in changes.items() if k != "branch_protection"})
    for c in sc.github["main_commits"]:
        pr = next(p for p in sc.github["pulls"] if p["number"] == c["pulls"][0])
        c["author"]["login"] = pr["merged_by"]["login"]

    active = [e for e in sc.hr if e["status"] != "Terminated"]
    sc["ops"] = _build_backups(rng, window, active, planted_ok=True)
    return sc


def baseline_as_of(sc: Scenario) -> datetime:
    return datetime.fromisoformat(sc.meta["as_of"].replace("Z", "+00:00"))


def _is_planted_person(emp: dict, sc: Scenario) -> bool:
    local = emp["email"].split("@")[0]
    for v in sc.planted.values():
        for item in v:
            text = item[0] if isinstance(item, tuple) else str(item)
            if text.split("@")[0] == local:
                return True
    return False
