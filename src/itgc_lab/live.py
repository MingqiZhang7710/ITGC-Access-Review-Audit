"""Live (hybrid) run: Keycloak, GitHub and optionally Entra ID are real; HR, backups, the
recertification records and GitHub org teams stay simulated. Every export says which it is.

Steps (each a CLI command, state kept in <run>/state.json):
  live-setup     create the demo repository and invite the reviewer
  live-seed      seed Keycloak (+ Entra) from the scenario and make the baseline changes in GitHub
  live-baseline  extract, test, and write the remediation plan
  live-remediate apply the plan to the live systems, then make the retest-window changes
  live-retest    extract again, test, and build the deliverables
  live-teardown  delete lab users/groups, the Keycloak realm and (optionally) the demo repository
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .analytics.recert import generate_campaign, sign_off
from .config import Window, iso, load_config, parse_ts
from .engine import pass_rate, run_tests
from .exports import write_capture
from .remediation import PROTECTION, apply_simulated, build_plan
from .scenario import build_retest_world, build_scenario


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


class Run:
    def __init__(self, root: Path):
        self.root = root
        self.path = root / "state.json"
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.state, indent=2, default=str), encoding="utf-8")

    # -------------------------------------------------------------- shared objects
    def cfg(self):
        cfg = load_config(live_as_of=parse_ts(self.state["as_of"]))
        if "remediated_at" in self.state:
            rem = parse_ts(self.state["remediated_at"])
            end = parse_ts(self.state.get("retest_as_of", iso(_now())))
            cfg.retest = Window("retest", rem.date(), end.date(), end)
            cfg.remediation_date = rem.date()
        return cfg

    def scenario(self):
        return build_scenario(self.cfg())

    def gh(self):
        from .connectors.github import GitHub
        return GitHub(self.state["repo"])

    def reviewer(self):
        """The reviewer's token: GH_REVIEWER_TOKEN in .env, or the reviewer logged in to the gh CLI."""
        from .connectors.github import GitHub, gh_cli_token, read_env
        tok = read_env().get("GH_REVIEWER_TOKEN") or gh_cli_token(self.state.get("reviewer"))
        if not tok:
            raise SystemExit("no reviewer token: run 'gh auth login' as the reviewer account, "
                             "or set GH_REVIEWER_TOKEN in .env")
        return GitHub(self.state["repo"], token=tok)

    def live_systems(self, start: datetime, end: datetime) -> dict:
        from .connectors.keycloak import Keycloak
        live = {"keycloak": Keycloak(), "github": (self.gh(), start, end)}
        if self.state.get("entra"):
            from .connectors.entra import Entra
            live["entra"] = Entra()
        return live


# ------------------------------------------------------------------ commands

def setup(run: Run, repo: str, reviewer: str) -> None:
    from .connectors.github import GitHub
    gh = GitHub(repo)
    gh.create_repo("Throwaway change pipeline for the ITGC & Access Review Audit Lab (fictional company; deleted after the run)")
    gh.invite(reviewer)
    run.state.update(repo=repo, reviewer=reviewer, repo_created_at=iso(_now()))
    run.save()
    print(f"created https://github.com/{repo} and invited {reviewer} (accept the invite with that account)")


def seed(run: Run, entra: bool) -> None:
    from .connectors.github import BASELINE_CHANGES, run_changes
    from .connectors.keycloak import Keycloak
    run.state.update(as_of=iso(_now()), entra=entra)
    sc = build_scenario(load_config(live_as_of=parse_ts(run.state["as_of"])))
    kc = Keycloak()
    kc.wait_ready()
    print("keycloak:", kc.seed(sc))
    if entra:
        from .connectors.entra import Entra
        print("entra:", Entra().seed(sc))
    reviewer = run.reviewer()
    run.state["baseline_start"] = iso(_now() - timedelta(seconds=5))
    run.save()
    print("github baseline changes:")
    run_changes(run.gh(), reviewer, BASELINE_CHANGES, prefix="LFC")
    run.state["baseline_end"] = iso(_now() + timedelta(seconds=5))
    run.save()


def baseline(run: Run) -> list:
    cfg = run.cfg()
    sc = build_scenario(cfg)
    start, end = parse_ts(run.state["baseline_start"]), parse_ts(run.state["baseline_end"])
    cap_dir = run.root / "evidence" / "baseline"
    write_capture(sc, cap_dir, extracted_at=iso(_now()), live=run.live_systems(start, end),
                  meta_extra={"change_period_start_ts": iso(start), "change_period_end_ts": iso(end),
                              "period_start": cfg.baseline.start.isoformat(), "period_end": cfg.baseline.end.isoformat(),
                              "as_of": iso(_now())})
    results = run_tests(cfg, cap_dir)
    plan = build_plan(results)
    (run.root / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    run.state["baseline_capture"] = str(cap_dir)
    run.save()
    _print(results, "baseline")
    return results


def remediate(run: Run) -> None:
    from .connectors.github import RETEST_CHANGES, remediate_repo, run_changes
    from .connectors.keycloak import Keycloak
    plan = json.loads((run.root / "plan.json").read_text(encoding="utf-8"))
    log = Keycloak().remediate(plan)
    entra = None
    if run.state.get("entra"):
        from .connectors.entra import Entra
        entra = Entra()
        log += entra.remediate(plan)
    gh = run.gh()
    for step in remediate_repo(gh, PROTECTION):
        log.append({"control": "ITGC-CM-04", "system": "github", "action": "protect_branch", "target": "main",
                    "detail": step, "status": "Done", "applied_at": iso(_now())})
    sim_only = [a for a in plan if a["system"] in ("register", "process")
                or (a["system"] == "github" and a["action"] != "protect_branch")]
    log += [dict(a, status="Done (simulated system)", applied_at=iso(_now())) for a in sim_only]
    run.state["remediated_at"] = iso(_now())
    run.save()

    # Business as usual in the retest window: leavers are disabled on time in the live systems.
    cfg = run.cfg()
    base = build_scenario(load_config(live_as_of=parse_ts(run.state["as_of"])))
    remediated = apply_simulated(base, plan, cfg.remediation_date)
    world = build_retest_world(cfg, base, remediated)
    from .connectors.keycloak import REALM, Keycloak as KC
    kc = KC()
    kc_users = {u["username"]: u for u in kc.users()}
    for e in world.hr:
        if e["status"] == "Terminated" and e["termination_date"] >= cfg.retest.start:
            local = e["email"].split("@")[0]
            if local in kc_users and kc_users[local]["enabled"]:
                kc.call("PUT", f"/{REALM}/users/{kc_users[local]['id']}", json={"enabled": False})
            if entra:
                entra.disable(local)
            log.append({"control": "ITGC-AC-01", "system": "bau", "action": "disable_leaver", "target": local,
                        "detail": f"Leaver on {e['termination_date']} disabled on time (retest window activity)",
                        "status": "Done", "applied_at": iso(_now())})
    (run.root / "remediation_log.json").write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"remediation: {len(log)} actions logged")
    run.state["retest_start"] = iso(_now() - timedelta(seconds=2))
    run.save()
    print("github retest changes (under branch protection):")
    run_changes(gh, run.reviewer(), RETEST_CHANGES, prefix="LFC")
    run.state["retest_end"] = iso(_now() + timedelta(seconds=5))
    run.save()


def retest(run: Run, out: Path) -> dict:
    from .deliverables import build_deliverables
    run.state["retest_as_of"] = iso(_now())
    run.save()
    cfg = run.cfg()
    base_sc = build_scenario(load_config(live_as_of=parse_ts(run.state["as_of"])))
    plan = json.loads((run.root / "plan.json").read_text(encoding="utf-8"))
    remediated = apply_simulated(base_sc, plan, cfg.remediation_date)
    world = build_retest_world(cfg, base_sc, remediated)
    extract_at = parse_ts(run.state["remediated_at"]) + timedelta(minutes=1)
    owners = {(s["system"], s["account"]): s["owner_employee_id"] for s in remediated.reference["service_accounts"]}
    campaign = generate_campaign(remediated, extract_at=extract_at, signoff_days=cfg.thresholds["recert_signoff_days"],
                                 owner_of_service=owners)
    trail = sign_off(campaign, decisions={}, signed_at_for=lambda rid: extract_at + timedelta(minutes=2 + int(rid[1:]) % 8))
    world["recert"] = campaign
    start, end = parse_ts(run.state["retest_start"]), parse_ts(run.state["retest_end"])
    cap_dir = run.root / "evidence" / "retest"
    write_capture(world, cap_dir, extracted_at=iso(_now()), live=run.live_systems(start, end),
                  meta_extra={"change_period_start_ts": iso(start), "change_period_end_ts": iso(end),
                              "period_start_ts": run.state["remediated_at"],
                              "period_start": cfg.retest.start.isoformat(), "period_end": cfg.retest.end.isoformat(),
                              "as_of": run.state["retest_as_of"]})
    base_results = run_tests(cfg, Path(run.state["baseline_capture"]))
    ret_results = run_tests(cfg, cap_dir)
    log = json.loads((run.root / "remediation_log.json").read_text(encoding="utf-8"))
    result = {"baseline": base_results, "retest": ret_results, "plan": log,
              "baseline_capture": Path(run.state["baseline_capture"]), "retest_capture": cap_dir,
              "campaign": campaign, "trail": trail, "mode": "hybrid-live", "remediation_date": cfg.remediation_date}
    out.mkdir(parents=True, exist_ok=True)
    build_deliverables(result, cfg, out)
    _print(base_results, "baseline")
    _print(ret_results, "retest")
    return result


def teardown(run: Run, delete_repo: bool) -> None:
    from .connectors.keycloak import Keycloak
    try:
        Keycloak().teardown()
        print("keycloak realm deleted")
    except Exception as exc:  # noqa: BLE001
        print("keycloak:", exc)
    if run.state.get("entra"):
        from .connectors.entra import Entra
        print("entra:", Entra().teardown())
    if delete_repo and run.state.get("repo"):
        run.gh().delete_repo()
        print(f"deleted {run.state['repo']}")
    run.state["torn_down_at"] = iso(_now())
    run.save()


def _print(results, label) -> None:
    p, n, rate = pass_rate(results)
    print(f"{label}: {p}/{n} effective ({rate:.1f}%)")
    for r in results:
        print(f"    {r.control_id:11s} {len(r.exceptions):3d} exceptions  {r.conclusion}")
