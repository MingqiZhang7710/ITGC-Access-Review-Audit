"""Live-mode CLI commands."""
from __future__ import annotations

from pathlib import Path

LIVE = ("entra-login", "live-setup", "live-seed", "live-baseline", "live-remediate", "live-retest", "live-teardown")


def add_parsers(sub) -> None:
    sub.add_parser("entra-login", help="sign in to Microsoft Graph with a device code")
    for name, helptext in (("live-setup", "create the GitHub demo repository and invite the reviewer"),
                           ("live-seed", "seed Keycloak (+ Entra) and make the baseline GitHub changes"),
                           ("live-baseline", "extract from the live systems and test"),
                           ("live-remediate", "apply the remediation plan, then make retest-window changes"),
                           ("live-retest", "extract again, test and write deliverables"),
                           ("live-teardown", "delete lab users, groups, realm (and the demo repo)")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--run", type=Path, default=Path("runs/live"))
        if name == "live-setup":
            p.add_argument("--repo", required=True, help="owner/name of the demo repository to create")
            p.add_argument("--reviewer", required=True, help="GitHub login of the independent reviewer")
        if name == "live-seed":
            p.add_argument("--entra", action="store_true", help="also seed the Entra ID tenant")
        if name == "live-retest":
            p.add_argument("--out", type=Path, default=None)
        if name == "live-teardown":
            p.add_argument("--delete-repo", action="store_true")


def dispatch(args) -> int:
    if args.cmd == "entra-login":
        from .entra import device_login
        device_login()
        return 0
    from .. import live
    run = live.Run(args.run)
    if args.cmd == "live-setup":
        live.setup(run, args.repo, args.reviewer)
    elif args.cmd == "live-seed":
        live.seed(run, args.entra)
    elif args.cmd == "live-baseline":
        live.baseline(run)
    elif args.cmd == "live-remediate":
        live.remediate(run)
    elif args.cmd == "live-retest":
        live.retest(run, args.out or args.run / "deliverables")
    elif args.cmd == "live-teardown":
        live.teardown(run, args.delete_repo)
    else:
        raise SystemExit(f"unknown command {args.cmd}")
    return 0
