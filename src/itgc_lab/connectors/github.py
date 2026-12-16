"""GitHub REST API: build the demo change pipeline, extract the change population, remediate.

Commits are made with the Contents API, so no local git checkout is needed. The repository owner
(the gh CLI login) authors every change. A second account, whose token is read from
GH_REVIEWER_TOKEN in .env, gives the independent approvals.
"""
from __future__ import annotations

import base64
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from ..config import REPO_ROOT, iso, parse_ts
from ..evidence import Capture
from ..exports import P

API = "https://api.github.com"
TEMPLATE = REPO_ROOT / "demo-repo"
REMEDIATION_FILES = REPO_ROOT / "demo-repo-remediation"
APPROVED_LABEL = "change-approved"


def read_env(path: Path = REPO_ROOT / ".env") -> dict:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def gh_cli_token(user: str | None = None) -> str | None:
    """Token of an account logged in to the gh CLI (gh supports several accounts per host)."""
    cmd = ["gh", "auth", "token"] + (["--user", user] if user else [])
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.stdout.strip() or None


def owner_token(owner: str | None = None) -> str:
    tok = os.environ.get("GH_TOKEN") or gh_cli_token(owner)
    if not tok:
        raise RuntimeError("no GitHub token: run 'gh auth login'")
    return tok


def now_iso() -> str:
    return iso(datetime.now(timezone.utc))


class GitHub:
    def __init__(self, repo: str, token: str | None = None):
        self.repo = repo
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token or owner_token(repo.split('/')[0])}",
                               "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})

    # ------------------------------------------------------------------ plumbing
    def call(self, method: str, path: str, ok=(200, 201, 202, 204), **kw):
        url = path if path.startswith("http") else f"{API}{path}"
        for attempt in range(5):
            r = self.s.request(method, url, timeout=60, **kw)
            if r.status_code in (502, 503) or (r.status_code == 403 and "rate limit" in r.text.lower()):
                time.sleep(5 * (attempt + 1))
                continue
            break
        if r.status_code not in ok:
            raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    def pages(self, path: str, params: dict | None = None) -> list:
        out, url, params = [], f"{API}{path}", dict(params or {}, per_page=100)
        while url:
            r = self.s.get(url, params=params, timeout=60)
            if r.status_code != 200:
                raise RuntimeError(f"GitHub GET {path}: {r.status_code} {r.text[:200]}")
            data = r.json()
            out += data if isinstance(data, list) else data.get("check_runs", data.get("items", []))
            url, params = r.links.get("next", {}).get("url"), None
        return out

    @property
    def login(self) -> str:
        return self.call("GET", "/user")["login"]

    # ------------------------------------------------------------------ setup
    def create_repo(self, description: str) -> dict:
        name = self.repo.split("/")[1]
        repo = self.call("POST", "/user/repos", json={"name": name, "description": description, "private": False,
                                                      "has_wiki": False, "has_projects": False, "auto_init": True})
        time.sleep(2)
        for path in sorted(p for p in TEMPLATE.rglob("*") if p.is_file()):
            rel = path.relative_to(TEMPLATE).as_posix()
            self.put_file(rel, path.read_bytes(), f"Initialize {rel}", branch="main")
        self.call("POST", f"/repos/{self.repo}/labels", json={"name": APPROVED_LABEL, "color": "2ea44f",
                                                              "description": "Approved by the change advisory board"})
        return repo

    def invite(self, username: str) -> None:
        self.call("PUT", f"/repos/{self.repo}/collaborators/{username}", json={"permission": "push"})

    def put_file(self, path: str, content: bytes, message: str, *, branch: str) -> dict:
        existing = self.call("GET", f"/repos/{self.repo}/contents/{path}", ok=(200, 404), params={"ref": branch})
        if existing and existing.get("content") is not None and base64.b64decode(existing["content"]) == content:
            return existing                     # unchanged: no commit (keeps reruns idempotent)
        body = {"message": message, "content": base64.b64encode(content).decode(), "branch": branch}
        if existing and "sha" in existing:
            body["sha"] = existing["sha"]
        return self.call("PUT", f"/repos/{self.repo}/contents/{path}", json=body)

    def delete_file(self, path: str, message: str, *, branch: str) -> None:
        existing = self.call("GET", f"/repos/{self.repo}/contents/{path}", params={"ref": branch})
        self.call("DELETE", f"/repos/{self.repo}/contents/{path}",
                  json={"message": message, "sha": existing["sha"], "branch": branch})

    def head(self, branch: str = "main") -> str:
        return self.call("GET", f"/repos/{self.repo}/git/ref/heads/{branch}")["object"]["sha"]

    def branch(self, name: str, from_branch: str = "main") -> None:
        self.call("POST", f"/repos/{self.repo}/git/refs", json={"ref": f"refs/heads/{name}", "sha": self.head(from_branch)})

    def ticket(self, title: str, approved: bool) -> int:
        issue = self.call("POST", f"/repos/{self.repo}/issues",
                          json={"title": f"Change request: {title}",
                                "body": "Change ticket for the ITGC lab. Approval = the change-approved label."})
        if approved:
            self.call("POST", f"/repos/{self.repo}/issues/{issue['number']}/labels", json={"labels": [APPROVED_LABEL]})
        return issue["number"]

    def open_pr(self, branch: str, title: str, body: str) -> dict:
        return self.call("POST", f"/repos/{self.repo}/pulls", json={"title": title, "head": branch, "base": "main",
                                                                    "body": body})

    def wait_checks(self, sha: str, expected: int = 1, timeout: int = 600) -> list:
        deadline = time.time() + timeout
        while time.time() < deadline:
            runs = self.call("GET", f"/repos/{self.repo}/commits/{sha}/check-runs")["check_runs"]
            if len(runs) >= expected and all(r["status"] == "completed" for r in runs):
                return runs
            time.sleep(8)
        raise TimeoutError(f"checks for {sha} did not complete")

    def merge(self, number: int, title: str) -> dict:
        return self.call("PUT", f"/repos/{self.repo}/pulls/{number}/merge",
                         json={"merge_method": "merge", "commit_title": f"Merge pull request #{number}: {title}"})

    def protect(self, protection: dict) -> dict:
        # The PUT body uses booleans where the GET response uses {"enabled": bool} objects.
        body = {k: (v["enabled"] if isinstance(v, dict) and set(v) == {"enabled"} else v) for k, v in protection.items()}
        return self.call("PUT", f"/repos/{self.repo}/branches/main/protection", json=body)

    def delete_repo(self) -> None:
        self.call("DELETE", f"/repos/{self.repo}")

    # ------------------------------------------------------------------ extract
    def extract(self, cap: Capture, start: datetime, end: datetime, prefix: str) -> None:
        pulls = []
        for p in self.pages(f"/repos/{self.repo}/pulls", {"state": "closed", "base": "main", "sort": "created"}):
            if not p.get("merged_at") or not (start <= parse_ts(p["merged_at"]) <= end):
                continue
            n = p["number"]
            reviews = self.pages(f"/repos/{self.repo}/pulls/{n}/reviews")
            commits = self.pages(f"/repos/{self.repo}/pulls/{n}/commits")
            runs = self.pages(f"/repos/{self.repo}/commits/{p['head']['sha']}/check-runs")
            pulls.append({"number": n, "title": p["title"], "body": p.get("body"), "user": {"login": p["user"]["login"]},
                          "created_at": p["created_at"], "merged_at": p["merged_at"],
                          "merged_by": {"login": (self.call("GET", f"/repos/{self.repo}/pulls/{n}")["merged_by"] or {}).get("login")},
                          "base": {"ref": p["base"]["ref"]}, "head": {"ref": p["head"]["ref"], "sha": p["head"]["sha"]},
                          "merge_commit_sha": p.get("merge_commit_sha"), "commits": [c["sha"] for c in commits],
                          "reviews": [{"user": {"login": r["user"]["login"]}, "state": r["state"],
                                       "commit_id": r.get("commit_id"), "submitted_at": r.get("submitted_at")}
                                      for r in reviews],
                          "check_runs": [{"name": c["name"], "head_sha": c["head_sha"], "status": c["status"],
                                          "conclusion": c["conclusion"], "completed_at": c["completed_at"]}
                                         for c in runs]})
        q = f"repo:{self.repo} is:pr is:merged base:main merged:{iso(start)}..{iso(end)}"
        total = None
        for _ in range(6):     # the search index can lag a few seconds behind recent merges
            total = self.call("GET", "/search/issues", params={"q": q})["total_count"]
            if total == len(pulls):
                break
            time.sleep(10)
        extracted = now_iso()
        cap.write(P["gh_pulls"], sorted(pulls, key=lambda p: p["number"]), source=f"GitHub ({self.repo})",
                  query=f"GET /repos/{self.repo}/pulls?state=closed&base=main (merged_at in [{iso(start)}, {iso(end)}]) "
                        "+ /pulls/{n}/reviews + /pulls/{n}/commits + /commits/{head}/check-runs",
                  record_count=len(pulls), control_total=total, control_total_source=f"GET /search/issues?q={q} total_count",
                  extracted_at=extracted, notes="Live API export")
        commits = []
        for c in self.pages(f"/repos/{self.repo}/commits", {"sha": "main", "since": iso(start), "until": iso(end)}):
            prs = self.call("GET", f"/repos/{self.repo}/commits/{c['sha']}/pulls")
            commits.append({"sha": c["sha"], "author": {"login": (c.get("author") or {}).get("login")},
                            "commit": {"message": c["commit"]["message"],
                                       "committer": {"date": c["commit"]["committer"]["date"]}},
                            "pulls": [p["number"] for p in prs if p.get("merged_at")]})
        commits.sort(key=lambda c: c["commit"]["committer"]["date"])
        cap.write(P["gh_commits"], commits, source=f"GitHub ({self.repo})",
                  query=f"GET /repos/{self.repo}/commits?sha=main&since={iso(start)}&until={iso(end)} + /commits/{{sha}}/pulls",
                  record_count=len(commits), extracted_at=extracted, notes="Live API export")
        prot = self.call("GET", f"/repos/{self.repo}/branches/main/protection", ok=(200, 404))
        if prot and "message" not in prot:
            prot = {k: v for k, v in prot.items() if k != "url"}
            if prot.get("required_status_checks"):
                prot["required_status_checks"] = {k: prot["required_status_checks"].get(k) for k in ("strict", "contexts", "checks")}
        cap.write(P["gh_protection"], prot, source=f"GitHub ({self.repo})",
                  query=f"GET /repos/{self.repo}/branches/main/protection", record_count=1, extracted_at=extracted,
                  notes="Live API export")
        tickets = []
        for i in self.pages(f"/repos/{self.repo}/issues", {"state": "all"}):
            if "pull_request" in i:
                continue
            labels = [lb["name"] for lb in i["labels"]]
            approved_at = None
            if APPROVED_LABEL in labels:
                ev = [e for e in self.pages(f"/repos/{self.repo}/issues/{i['number']}/events")
                      if e["event"] == "labeled" and e.get("label", {}).get("name") == APPROVED_LABEL]
                approved_at = ev[0]["created_at"] if ev else None
            tickets.append({"key": f"{prefix}-{i['number']}", "title": i["title"],
                            "status": "Approved" if approved_at else "Open", "approved_at": approved_at,
                            "created_at": i["created_at"], "approver": "Change Advisory Board (label)" if approved_at else None})
        cap.write(P["tickets"], sorted(tickets, key=lambda t: int(t["key"].split("-")[1])),
                  source=f"GitHub Issues ({self.repo})",
                  query=f"GET /repos/{self.repo}/issues?state=all (issues only) + /issues/{{n}}/events (labeled)",
                  record_count=len(tickets), extracted_at=extracted, notes="Live API export; ticket key = LFC-<issue number>")


# --------------------------------------------------------------------------- the demo change plan

BASELINE_CHANGES = [
    # (kind, title)
    ("good", "Add Kansas City lane surcharge table"), ("good", "Round fuel surcharge half-up"),
    ("self_merge", "Hotfix diesel threshold"), ("good", "Add hazmat accessorial rule"),
    ("ci_fail", "Change minimum charge rule"), ("good", "Add liftgate accessorial"),
    ("no_ticket", "Tweak residential delivery fee"), ("good", "Document rate rounding policy"),
    ("stale", "Add detention time rule"), ("good", "Add Omaha cross-dock fee"),
    ("ticket_open", "Raise peak season multiplier"), ("self_merge", "Quick fix to pallet count"),
    ("good", "Add Denver fuel index source"), ("direct_push", "Emergency rate table patch"),
    ("good", "Add weekend pickup rule"), ("ci_fail", "Refactor accessorial lookup"),
    ("good", "Add inside delivery accessorial"), ("no_ticket", "Adjust limited access fee"),
    ("good", "Add appointment scheduling fee"), ("direct_push", "Bump default currency precision"),
]
RETEST_CHANGES = [("good", t) for t in (
    "Add redelivery fee", "Add tradeshow delivery rule", "Add reweigh charge", "Add sort and segregate fee",
    "Add notify-before-delivery fee", "Add storage per day rule", "Add blind shipment fee", "Add COD handling fee")]


def _rule_file(slug: str, n: int, failing: bool = False) -> tuple[str, bytes, str, bytes]:
    code = f'"""Rule added by change {n}: {slug}."""\nRULE_ID = "{slug}"\nAMOUNT_CENTS = {500 + 25 * n}\n'
    expected = "0" if failing else f"{500 + 25 * n}"
    test = (f"from rates.rules.{slug} import AMOUNT_CENTS\n\n\ndef test_{slug}_amount():\n"
            f"    assert AMOUNT_CENTS == {expected}\n")
    return f"rates/rules/{slug}.py", code.encode(), f"tests/test_{slug}.py", test.encode()


def run_changes(gh: GitHub, reviewer: GitHub | None, changes: list, *, prefix: str, log=print) -> list[dict]:
    """Create tickets, branches and PRs for every change, then approve and merge them as planned."""
    if not (gh.call("GET", f"/repos/{gh.repo}/contents/rates/rules/__init__.py", ok=(200, 404)) or {}).get("sha"):
        gh.put_file("rates/rules/__init__.py", b"", "Create rules package", branch="main")
    opened = []
    for idx, (kind, title) in enumerate(changes, 1):
        slug = "r_" + "_".join(title.lower().replace("-", " ").split()[:4])
        n_ticket = None if kind == "no_ticket" else gh.ticket(title, approved=(kind != "ticket_open"))
        code_path, code, test_path, test = _rule_file(slug, idx, failing=(kind == "ci_fail"))
        if kind == "direct_push":
            gh.put_file(code_path, code, f"{title} (direct to main)", branch="main")
            log(f"  direct push: {title}")
            opened.append({"kind": kind, "title": title})
            continue
        branch = f"change/{slug}"
        gh.branch(branch)
        gh.put_file(code_path, code, title, branch=branch)
        gh.put_file(test_path, test, f"Test for {title}", branch=branch)
        key = f"{prefix}-{n_ticket}" if n_ticket else None
        pr_title = f"{key}: {title}" if key else title
        body = f"Change ticket: {key}\n\nAdds rule `{slug}` with a unit test." if key else "Small tweak, no ticket."
        pr = gh.open_pr(branch, pr_title, body)
        opened.append({"kind": kind, "title": pr_title, "number": pr["number"], "branch": branch,
                       "test_path": test_path, "slug": slug})
        log(f"  PR #{pr['number']} opened ({kind}): {pr_title}")
    for o in sorted(opened, key=lambda o: o["kind"] == "ci_fail"):
        if "number" not in o:
            continue
        pr = gh.call("GET", f"/repos/{gh.repo}/pulls/{o['number']}")
        expected = len(list((REPO_ROOT / "demo-repo" / ".github" / "workflows").glob("*.yml")))
        if gh.call("GET", f"/repos/{gh.repo}/contents/.github/workflows/ticket-link.yml", ok=(200, 404),
                   params={"ref": "main"}).get("sha"):
            expected += 1
        gh.wait_checks(pr["head"]["sha"], expected=expected)
        if o["kind"] != "self_merge":
            if reviewer is None:
                raise RuntimeError("GH_REVIEWER_TOKEN is required for approvals")
            reviewer.call("POST", f"/repos/{gh.repo}/pulls/{o['number']}/reviews",
                          json={"event": "APPROVE", "commit_id": pr["head"]["sha"], "body": "Reviewed - LGTM"})
        if o["kind"] == "stale":
            gh.put_file(o["test_path"].replace("tests/test_", "rates/rules/notes_") .replace(".py", ".txt"),
                        b"follow-up edit after approval\n", "Follow-up edit after approval", branch=o["branch"])
            time.sleep(3)
            new_head = gh.call("GET", f"/repos/{gh.repo}/pulls/{o['number']}")["head"]["sha"]
            gh.wait_checks(new_head, expected=expected)
        gh.merge(o["number"], o["title"])
        log(f"  PR #{o['number']} merged ({o['kind']})")
    return opened


def remediate_repo(gh: GitHub, protection: dict) -> list[str]:
    """Fix main (remove failing tests, add the ticket-link check), then enable branch protection."""
    done = []
    for path in sorted(p for p in REMEDIATION_FILES.rglob("*") if p.is_file()):
        rel = path.relative_to(REMEDIATION_FILES).as_posix()
        gh.put_file(rel, path.read_bytes(), f"Remediation: add {rel}", branch="main")
        done.append(f"added {rel}")
    for item in gh.call("GET", f"/repos/{gh.repo}/contents/tests", params={"ref": "main"}):
        content = gh.call("GET", item["url"])
        text = base64.b64decode(content["content"]).decode()
        if "== 0\n" in text:
            gh.delete_file(item["path"], f"Remediation: remove failing test {item['path']}", branch="main")
            done.append(f"removed failing {item['path']}")
    gh.protect(protection)
    done.append("branch protection enabled on main")
    return done
