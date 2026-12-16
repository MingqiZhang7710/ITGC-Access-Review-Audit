"""Command line: python -m itgc_lab <command>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .engine import pass_rate
from .evidence import verify


def _print_summary(run: dict, out: Path) -> None:
    for label in ("baseline", "retest"):
        p, n, rate = pass_rate(run[label])
        print(f"{label:9s} {p}/{n} controls effective ({rate:.1f}%)")
        for r in run[label]:
            extra = f", {len(r.mitigated)} mitigated" if r.mitigated else ""
            print(f"    {r.control_id:11s} {len(r.exceptions):3d} exceptions{extra:15s} {r.conclusion}")
    print(f"deliverables written to {out}")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="itgc_lab", description="SOX ITGC access review and change management lab")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("simulate", help="run the full audit cycle on simulated systems (reproducible)")
    s.add_argument("--out", type=Path, default=Path("outputs/demo"))
    s.add_argument("--force", action="store_true", help="replace an existing output directory")
    v = sub.add_parser("verify", help="re-check every SHA-256 in an evidence capture")
    v.add_argument("capture", type=Path)
    from .connectors import live_cli
    live_cli.add_parsers(sub)
    args = ap.parse_args(argv)

    if args.cmd == "simulate":
        from .deliverables import build_deliverables
        from .pipeline import run_simulated
        cfg = load_config()
        run = run_simulated(cfg, args.out, force=args.force)
        build_deliverables(run, cfg, args.out)
        _print_summary(run, args.out)
        return 0
    if args.cmd == "verify":
        problems = verify(args.capture)
        for p in problems:
            print(p)
        print("OK: all files match the manifest" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    return live_cli.dispatch(args)


if __name__ == "__main__":
    raise SystemExit(main())
