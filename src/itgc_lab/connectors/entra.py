"""Microsoft Entra ID through Microsoft Graph: device-code sign-in, seed, extract, remediate, teardown.

Sign-in uses the OAuth 2.0 device authorization grant with the public "Microsoft Graph Command
Line Tools" client. The person signs in on microsoft.com/devicelogin, so the lab never sees a
password. The refresh token is cached in .lab/ (Git-ignored) and deleted by teardown.

Every lab object carries companyName "Larkspur Freight Co. (lab)" (users) or the description
"ITGC lab" (groups). Extraction and teardown filter on those markers and never touch other
objects in the tenant.
"""
from __future__ import annotations

import json
import os
import secrets
import string
import time
from datetime import datetime, timezone

import requests

from ..config import REPO_ROOT, iso
from ..evidence import Capture
from ..exports import P

CLIENT_ID = "14d82eec-204b-4c2f-b7e8-296a70dab67e"   # Microsoft Graph Command Line Tools (public client)
SCOPES = ("User.ReadWrite.All Group.ReadWrite.All UserAuthenticationMethod.ReadWrite.All "
          "AuditLog.Read.All Directory.Read.All offline_access")
def _login_base() -> str:
    """Tenant-specific authority (ENTRA_TENANT in .env). Needed when the admin is a personal Microsoft
    account, which is a member of its own default directory but cannot use the 'organizations' endpoint."""
    from .github import read_env
    tenant = os.environ.get("ENTRA_TENANT") or read_env().get("ENTRA_TENANT") or "organizations"
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0"
COMPANY = "Larkspur Freight Co. (lab)"
GROUP_MARK = "ITGC lab"
TOKEN_FILE = REPO_ROOT / ".lab" / "entra_token.json"


def device_login(print_fn=print) -> dict:
    r = requests.post(f"{_login_base()}/devicecode", data={"client_id": CLIENT_ID, "scope": SCOPES}, timeout=30)
    r.raise_for_status()
    dc = r.json()
    print_fn(f"DEVICE CODE: {dc['user_code']}  ->  open {dc['verification_uri']} and sign in", flush=True)
    deadline = time.time() + dc["expires_in"]
    while time.time() < deadline:
        time.sleep(dc.get("interval", 5))
        t = requests.post(f"{_login_base()}/token", data={"client_id": CLIENT_ID, "device_code": dc["device_code"],
                                                  "grant_type": "urn:ietf:params:oauth:grant-type:device_code"},
                          timeout=30).json()
        if "access_token" in t:
            _save(t)
            print_fn("Signed in; token cached in .lab/entra_token.json", flush=True)
            return t
        if t.get("error") not in ("authorization_pending", "slow_down"):
            raise RuntimeError(f"device login failed: {t.get('error')}: {t.get('error_description', '')[:200]}")
    raise TimeoutError("device code expired")


def _save(t: dict) -> None:
    TOKEN_FILE.parent.mkdir(exist_ok=True)
    t["obtained_at"] = time.time()
    TOKEN_FILE.write_text(json.dumps(t), encoding="utf-8")


def _password() -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^*-_"
    return "Lab!" + "".join(secrets.choice(alphabet) for _ in range(28)) + "9a"


class Entra:
    def __init__(self):
        if not TOKEN_FILE.exists():
            raise RuntimeError("not signed in: run 'python -m itgc_lab entra-login' first")
        self.tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        self.s = requests.Session()
        self._domain = None

    # ------------------------------------------------------------------ plumbing
    def _auth(self) -> None:
        if time.time() - self.tok["obtained_at"] > self.tok.get("expires_in", 3600) - 300:
            r = requests.post(f"{_login_base()}/token", data={"client_id": CLIENT_ID, "grant_type": "refresh_token",
                                                      "refresh_token": self.tok["refresh_token"], "scope": SCOPES},
                              timeout=30)
            r.raise_for_status()
            self.tok = r.json()
            _save(self.tok)
        self.s.headers["Authorization"] = f"Bearer {self.tok['access_token']}"

    def call(self, method: str, path: str, ok=(200, 201, 204), **kw):
        self._auth()
        url = path if path.startswith("http") else f"{GRAPH}{path}"
        for attempt in range(6):
            r = self.s.request(method, url, timeout=60, **kw)
            if r.status_code in (429, 503, 504):
                time.sleep(int(r.headers.get("Retry-After", 5 * (attempt + 1))))
                continue
            break
        if r.status_code not in ok:
            raise GraphError(r.status_code, f"Graph {method} {path.split('?')[0]}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    def pages(self, path: str, headers: dict | None = None) -> list:
        out, url = [], path
        while url:
            data = self.call("GET", url, headers=headers or {})
            out += data.get("value", [])
            url = data.get("@odata.nextLink")
        return out

    def batch(self, requests_: list[dict]) -> list[dict]:
        results = []
        for i in range(0, len(requests_), 20):
            chunk = [dict(r, id=str(n)) for n, r in enumerate(requests_[i:i + 20])]
            res = self.call("POST", "/$batch", json={"requests": chunk})["responses"]
            failed = [x for x in res if x["status"] >= 400]
            for x in failed:
                if x["status"] == 429:
                    time.sleep(10)
            if failed:
                raise GraphError(failed[0]["status"], f"batch item failed: {json.dumps(failed[0])[:300]}")
            results += sorted(res, key=lambda x: int(x["id"]))
        return results

    @property
    def domain(self) -> str:
        if not self._domain:
            self._domain = next(d["id"] for d in self.call("GET", "/domains")["value"] if d.get("isDefault"))
        return self._domain

    def me(self) -> dict:
        return self.call("GET", "/me?$select=userPrincipalName,id")

    # ------------------------------------------------------------------ seed
    def seed(self, sc) -> dict:
        if self.lab_users() or self.lab_groups():
            print("removing lab objects left by an earlier attempt:", self.teardown(forget_token=False))
        reqs, locals_ = [], []
        for u in sc.entra["users"]:
            local = u["userPrincipalName"].split("@")[0]
            body = {"accountEnabled": u["accountEnabled"], "displayName": u["displayName"], "mailNickname": local.replace(".", "")[:60],
                    "userPrincipalName": f"{local}@{self.domain}", "companyName": COMPANY, "usageLocation": "US",
                    "passwordProfile": {"password": _password(), "forceChangePasswordNextSignIn": True}}
            for k in ("employeeId", "department", "jobTitle"):
                if u.get(k):
                    body[k] = u[k]
            reqs.append({"method": "POST", "url": "/users", "headers": {"Content-Type": "application/json"}, "body": body})
            locals_.append(local)
        res = self.batch(reqs)
        ids = {local: r["body"]["id"] for local, r in zip(locals_, res)}
        sim_to_tenant = {u["id"]: ids[u["userPrincipalName"].split("@")[0]] for u in sc.entra["users"]}
        groups = {}
        for g, members in sc.entra["groups"].items():
            grp = self.call("POST", "/groups", json={"displayName": g, "mailEnabled": False, "mailNickname": g.lower(),
                                                     "securityEnabled": True, "description": GROUP_MARK})
            groups[g] = grp["id"]
            tenant_members = [sim_to_tenant[m] for m in members]
            for i in range(0, len(tenant_members), 20):
                self.call("PATCH", f"/groups/{grp['id']}", json={"members@odata.bind": [
                    f"{GRAPH}/directoryObjects/{m}" for m in tenant_members[i:i + 20]]})
        # MFA: register a fictional phone method for privileged members who have MFA in the scenario.
        mfa, n = 0, 0
        priv = {m for members in sc.entra["groups"].values() for m in members}
        for sim_id in sorted(priv):
            if any(x != "password" for x in sc.entra["auth_methods"].get(sim_id, [])):
                self._add_phone(sim_to_tenant[sim_id], n)
                mfa, n = mfa + 1, n + 1
        return {"users": len(ids), "groups": len(groups), "mfa_registered": mfa, "domain": self.domain}

    def _add_phone(self, user_id: str, n: int) -> None:
        # +61 491 570 156 is reserved by the Australian regulator (ACMA) for use in fiction; Graph rejects
        # the North American 555-01xx range as invalid. No SMS is sent when an admin registers a method.
        for attempt in range(12):          # new users take a while to replicate to the auth-methods service
            try:
                self.call("POST", f"/users/{user_id}/authentication/phoneMethods", ok=(200, 201, 409),
                          json={"phoneNumber": "+61 491570156", "phoneType": "mobile"})
                return
            except GraphError as e:
                if e.status == 400 and "already registered" in str(e):
                    return                     # idempotent rerun
                if e.status != 404 or attempt == 11:
                    raise
                time.sleep(10)

    # ------------------------------------------------------------------ extract
    def lab_users(self, select: str = "id,userPrincipalName") -> list[dict]:
        return self.pages(f"/users?$filter=companyName eq '{COMPANY}'&$count=true&$top=999&$select={select}",
                          headers={"ConsistencyLevel": "eventual"})

    def lab_groups(self) -> list[dict]:
        return [g for g in self.pages("/groups?$filter=startswith(displayName,'GRP-PRIV-')&$select=id,displayName,description")
                if g.get("description") == GROUP_MARK]

    def extract(self, cap: Capture, sc) -> None:
        """Export lab users, privileged groups and MFA registration. Fields the free tier cannot
        return are merged from the simulated scenario and the manifest says so."""
        base = "id,userPrincipalName,displayName,mail,accountEnabled,employeeId,department,jobTitle,createdDateTime,userType"
        notes = []
        try:
            users = self.lab_users(base + ",signInActivity")
            sign_in_live = True
        except GraphError as e:
            if e.status not in (400, 403):
                raise
            users = self.lab_users(base)
            sign_in_live = False
            notes.append(f"signInActivity unavailable ({e.status}: the tenant lacks an Entra ID P1/P2 licence); "
                         "lastSuccessfulSignInDateTime merged from the simulated sign-in log by UPN prefix")
        self._auth()
        r = self.s.get(f"{GRAPH}/users/$count", params={"$filter": f"companyName eq '{COMPANY}'"},
                       headers={"ConsistencyLevel": "eventual", "Authorization": self.s.headers["Authorization"]}, timeout=30)
        count = int(r.text) if r.status_code == 200 else None
        sim = {u["userPrincipalName"].split("@")[0]: u for u in sc.entra["users"]}
        for u in users:
            s = sim.get(u["userPrincipalName"].split("@")[0], {})
            u["createdDateTimeTenant"] = u.get("createdDateTime")
            u["createdDateTime"] = s.get("createdDateTime", u.get("createdDateTime"))
            if not sign_in_live or not u.get("signInActivity"):
                u["signInActivity"] = {"lastSuccessfulSignInDateTime":
                                       (s.get("signInActivity") or {}).get("lastSuccessfulSignInDateTime")}
        notes.append("createdDateTime is the provisioning date from the simulated onboarding log (lab accounts were "
                     "created at seed time); the tenant value is kept in createdDateTimeTenant")
        extracted = iso(datetime.now(timezone.utc))
        cap.write(P["entra_users"], {"@odata.context": f"{GRAPH}/$metadata#users", "value": users},
                  source=f"Microsoft Entra ID (tenant {self.domain})",
                  query=f"GET /v1.0/users?$filter=companyName eq '{COMPANY}'&$select={base}[,signInActivity]",
                  record_count=len(users), control_total=count,
                  control_total_source=f"GET /v1.0/users/$count?$filter=companyName eq '{COMPANY}'",
                  extracted_at=extracted, notes="Live Graph export. " + "; ".join(notes))
        groups, member_ids = [], set()
        for g in self.lab_groups():
            members = self.pages(f"/groups/{g['id']}/members?$select=id,userPrincipalName")
            member_ids |= {m["id"] for m in members}
            groups.append({"displayName": g["displayName"], "id": g["id"],
                           "members": [{"id": m["id"], "userPrincipalName": m.get("userPrincipalName")} for m in members]})
        cap.write(P["entra_groups"], {"value": groups}, source=f"Microsoft Entra ID (tenant {self.domain})",
                  query="GET /v1.0/groups?$filter=startswith(displayName,'GRP-PRIV-') (description 'ITGC lab') + /members",
                  record_count=sum(len(g["members"]) for g in groups), extracted_at=extracted, notes="Live Graph export")
        try:
            reg = self.pages("/reports/authenticationMethods/userRegistrationDetails")
            ids = {u["id"] for u in users}
            reg = [r for r in reg if r["id"] in ids]
            how = "GET /v1.0/reports/authenticationMethods/userRegistrationDetails (filtered to lab users)"
            note = "Live Graph export"
        except GraphError as e:
            if e.status not in (400, 403):
                raise
            reg = []
            by_id = {u["id"]: u for u in users}
            for uid in sorted(member_ids):
                methods = self.pages(f"/users/{uid}/authentication/methods")
                types = [m["@odata.type"].split(".")[-1].replace("AuthenticationMethod", "") for m in methods]
                strong = [t for t in types if t != "password"]
                reg.append({"id": uid, "userPrincipalName": by_id.get(uid, {}).get("userPrincipalName"),
                            "methodsRegistered": strong, "isMfaRegistered": bool(strong)})
            how = "GET /v1.0/users/{id}/authentication/methods for each privileged-group member"
            note = (f"userRegistrationDetails unavailable ({e.status}, premium report); MFA registration read per "
                    "privileged member from the authentication methods API, which is the population tested")
        cap.write(P["entra_mfa"], {"value": reg}, source=f"Microsoft Entra ID (tenant {self.domain})", query=how,
                  record_count=len(reg), extracted_at=extracted, notes=note)

    # ------------------------------------------------------------------ remediate
    def remediate(self, plan: list[dict]) -> list[dict]:
        users = {u["userPrincipalName"].split("@")[0].lower(): u for u in self.lab_users()}
        groups = {g["displayName"]: g["id"] for g in self.lab_groups()}
        log, n = [], 50
        for a in plan:
            if a["system"] != "entra":
                continue
            u = users.get(a["target"].split("@")[0].lower())
            if not u:
                log.append(dict(a, status="Target not found", applied_at=_now()))
                continue
            if a["action"] == "disable_account":
                self.call("PATCH", f"/users/{u['id']}", json={"accountEnabled": False})
            elif a["action"] == "remove_all_privileged":
                for gid in groups.values():
                    self.call("DELETE", f"/groups/{gid}/members/{u['id']}/$ref", ok=(204, 404))
            elif a["action"] == "remove_entitlement":
                self.call("DELETE", f"/groups/{groups[a['entitlement']]}/members/{u['id']}/$ref", ok=(204, 404))
            elif a["action"] == "require_mfa":
                self._add_phone(u["id"], n)
                n += 1
            else:
                log.append(dict(a, status="Unsupported", applied_at=_now()))
                continue
            log.append(dict(a, status="Done", applied_at=_now()))
        return log

    def disable(self, local: str) -> None:
        u = next(x for x in self.lab_users() if x["userPrincipalName"].split("@")[0].lower() == local.lower())
        self.call("PATCH", f"/users/{u['id']}", json={"accountEnabled": False})
        for g in self.lab_groups():
            self.call("DELETE", f"/groups/{g['id']}/members/{u['id']}/$ref", ok=(204, 404))

    # ------------------------------------------------------------------ teardown
    def teardown(self, forget_token: bool = True) -> dict:
        users, groups = self.lab_users(), self.lab_groups()
        for g in groups:
            self.call("DELETE", f"/groups/{g['id']}", ok=(204, 404))
        if users:
            self.batch([{"method": "DELETE", "url": f"/users/{u['id']}"} for u in users])
        time.sleep(5)
        purged = 0
        for kind, objs in (("microsoft.graph.user", users), ("microsoft.graph.group", groups)):
            for o in objs:
                try:
                    self.call("DELETE", f"/directory/deletedItems/{o['id']}", ok=(204, 404))
                    purged += 1
                except GraphError:
                    pass
        if forget_token:
            TOKEN_FILE.unlink(missing_ok=True)
        return {"users_deleted": len(users), "groups_deleted": len(groups), "permanently_purged": purged}


class GraphError(RuntimeError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _now() -> str:
    return iso(datetime.now(timezone.utc))
