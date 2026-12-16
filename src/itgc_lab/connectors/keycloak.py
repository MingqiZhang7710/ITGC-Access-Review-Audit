"""Keycloak Admin REST API: seed the ERP realm, extract the populations, apply remediation."""
from __future__ import annotations

import base64
import json
import os
import secrets
import time

import requests

from ..config import iso
from ..evidence import Capture
from ..exports import P

REALM = "larkspur-erp"


class Keycloak:
    def __init__(self, base: str | None = None, user: str | None = None, password: str | None = None):
        self.base = (base or os.environ.get("KC_URL", "http://127.0.0.1:8280")).rstrip("/")
        self.user = user or os.environ.get("KC_ADMIN_USER", "admin")
        self.password = password or os.environ.get("KC_ADMIN_PASSWORD", "admin-local-only")
        self.s = requests.Session()
        self._token_at = 0.0

    # ------------------------------------------------------------------ plumbing
    def _auth(self) -> None:
        if time.time() - self._token_at < 40:
            return
        r = self.s.post(f"{self.base}/realms/master/protocol/openid-connect/token",
                        data={"grant_type": "password", "client_id": "admin-cli", "username": self.user,
                              "password": self.password}, timeout=30)
        r.raise_for_status()
        self.s.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        self._token_at = time.time()

    def call(self, method: str, path: str, **kw):
        self._auth()
        r = self.s.request(method, f"{self.base}/admin/realms{path}", timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Keycloak {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else None

    def wait_ready(self, timeout: int = 180) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if requests.get(f"{self.base}/realms/master", timeout=5).status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(3)
        raise TimeoutError(f"Keycloak not reachable at {self.base}")

    # ------------------------------------------------------------------ seed
    def seed(self, sc) -> dict:
        """Create the realm, its roles and every user (with OTP where the scenario has it)."""
        try:
            self.call("DELETE", f"/{REALM}")
        except RuntimeError:
            pass
        self.call("POST", "", json={"realm": REALM, "enabled": True, "displayName": "Larkspur ERP (lab)",
                                    "eventsEnabled": True, "adminEventsEnabled": True,
                                    "adminEventsDetailsEnabled": True})
        # Keycloak 26 drops attributes that the user profile does not declare; keep employee_id etc.
        profile = self.call("GET", f"/{REALM}/users/profile")
        profile["unmanagedAttributePolicy"] = "ADMIN_EDIT"
        self.call("PUT", f"/{REALM}/users/profile", json=profile)
        roles = sorted({r for rs in sc.keycloak["role_mappings"].values() for r in rs})
        for r in roles:
            self.call("POST", f"/{REALM}/roles", json={"name": r, "description": f"ERP role {r}"})
        users = []
        for u in sc.keycloak["users"]:
            creds = sc.keycloak["credentials"].get(u["username"], [])
            rep = {k: u[k] for k in ("username", "email", "firstName", "lastName", "enabled", "createdTimestamp",
                                     "attributes", "requiredActions") if u.get(k) is not None}
            rep["emailVerified"] = bool(u.get("email"))
            rep["realmRoles"] = sc.keycloak["role_mappings"].get(u["username"], [])
            # No usable password: lab accounts cannot sign in. OTP secrets are random and never stored.
            rep["credentials"] = [{"type": "password", "value": secrets.token_urlsafe(32), "temporary": False}]
            if "otp" in creds:
                secret = base64.b32encode(secrets.token_bytes(20)).decode()
                rep["credentials"].append({
                    "type": "otp", "userLabel": "lab authenticator",
                    "secretData": json.dumps({"value": secret}),
                    "credentialData": json.dumps({"subType": "totp", "digits": 6, "counter": 0, "period": 30,
                                                  "algorithm": "HmacSHA1"})})
            users.append(rep)
        res = self.call("POST", f"/{REALM}/partialImport", json={"ifResourceExists": "FAIL", "users": users})
        return {"roles": len(roles), "users": len(users), "import": {k: res.get(k) for k in ("added", "skipped")}}

    # ------------------------------------------------------------------ extract
    def users(self) -> list[dict]:
        return self.call("GET", f"/{REALM}/users", params={"briefRepresentation": "false", "max": 10000})

    def extract(self, cap: Capture) -> None:
        users = self.users()
        count = self.call("GET", f"/{REALM}/users/count")
        roles, creds = {}, {}
        for u in users:
            mapped = self.call("GET", f"/{REALM}/users/{u['id']}/role-mappings/realm") or []
            roles[u["username"]] = sorted(r["name"] for r in mapped if not r["name"].startswith("default-roles-")
                                          and r["name"] not in ("offline_access", "uma_authorization"))
            types = [c["type"] for c in self.call("GET", f"/{REALM}/users/{u['id']}/credentials") or []]
            creds[u["username"]] = {"credentials": types, "requiredActions": u.get("requiredActions", [])}
        roles = {k: v for k, v in roles.items() if v}
        now = iso_now()
        cap.write(P["kc_users"], users, source=f"Keycloak {self.base} (realm {REALM})",
                  query=f"GET /admin/realms/{REALM}/users?briefRepresentation=false&max=10000",
                  record_count=len(users), control_total=count,
                  control_total_source=f"GET /admin/realms/{REALM}/users/count", extracted_at=now,
                  notes="Live API export. last_login_at is an application attribute seeded from the scenario, "
                        "because Keycloak itself keeps no last-login field.")
        cap.write(P["kc_roles"], roles, source=f"Keycloak {self.base} (realm {REALM})",
                  query=f"GET /admin/realms/{REALM}/users/{{id}}/role-mappings/realm (per user)",
                  record_count=sum(len(v) for v in roles.values()), extracted_at=now, notes="Live API export")
        cap.write(P["kc_creds"], creds, source=f"Keycloak {self.base} (realm {REALM})",
                  query=f"GET /admin/realms/{REALM}/users/{{id}}/credentials (types only, no secrets)",
                  record_count=len(creds), extracted_at=now, notes="Live API export")

    # ------------------------------------------------------------------ remediate
    def remediate(self, plan: list[dict]) -> list[dict]:
        by_name = {u["username"]: u for u in self.users()}
        log = []
        for a in plan:
            if a["system"] != "keycloak":
                continue
            u = by_name.get(a["target"])
            if not u:
                log.append(dict(a, status="Target not found", applied_at=iso_now()))
                continue
            if a["action"] == "disable_account":
                self.call("PUT", f"/{REALM}/users/{u['id']}", json={"enabled": False})
            elif a["action"] == "remove_entitlement":
                role = self.call("GET", f"/{REALM}/roles/{a['entitlement']}")
                self.call("DELETE", f"/{REALM}/users/{u['id']}/role-mappings/realm", json=[role])
            elif a["action"] == "require_mfa":
                actions = sorted(set(u.get("requiredActions", [])) | {"CONFIGURE_TOTP"})
                self.call("PUT", f"/{REALM}/users/{u['id']}", json={"requiredActions": actions})
            else:
                log.append(dict(a, status="Unsupported", applied_at=iso_now()))
                continue
            log.append(dict(a, status="Done", applied_at=iso_now()))
        return log

    def teardown(self) -> None:
        self.call("DELETE", f"/{REALM}")


def iso_now() -> str:
    from datetime import datetime, timezone
    return iso(datetime.now(timezone.utc))
