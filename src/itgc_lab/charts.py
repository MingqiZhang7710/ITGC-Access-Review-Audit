"""Static PNG charts for the report and README (light surface, direct labels)."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from .analytics.common import TestResult  # noqa: E402
from .engine import pass_rate  # noqa: E402

SURFACE, TEXT, TEXT2, GRID = "#ffffff", "#191919", "#666666", "#e6e6e6"
SERIES_1, SERIES_2 = "#257de0", "#f47230"   # reference palette slots 1-2 (validated adjacent pair)


def _style(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT2, length=0, labelsize=9)


def pass_rate_chart(base: list[TestResult], retest: list[TestResult], path: Path, *, subtitle: str) -> Path:
    bp, bn, br = pass_rate(base)
    rp, rn, rr = pass_rate(retest)
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    xs = [0, 1]
    ax.bar(xs, [br, rr], width=0.42, color=SERIES_1, zorder=3)
    for x, v, p, n in zip(xs, [br, rr], [bp, rp], [bn, rn]):
        ax.text(x, v + 2.5, f"{v:.1f}%  ({p}/{n} controls)", ha="center", va="bottom", color=TEXT, fontsize=10)
    ax.set_xticks(xs, ["Baseline test", "Retest after remediation"], color=TEXT)
    ax.set_ylim(0, 112)
    ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.yaxis.grid(True, color=GRID, linewidth=0.8, zorder=0)
    ax.set_title("Controls operating effectively", loc="left", color=TEXT, fontsize=12, pad=18)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, color=TEXT2, fontsize=8.5)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    return path


def exceptions_chart(base: list[TestResult], retest: list[TestResult], path: Path) -> Path:
    ids = [r.control_id.replace("ITGC-", "") for r in base]
    b = [len(r.exceptions) for r in base]
    rmap = {r.control_id: len(r.exceptions) + len(r.mitigated) for r in retest}
    rt = [rmap.get(r.control_id, 0) for r in base]
    fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=200)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    ys = list(range(len(ids)))[::-1]
    h = 0.36
    ax.barh([y + h / 2 + 0.02 for y in ys], b, height=h, color=SERIES_1, label="Baseline", zorder=3)
    ax.barh([y - h / 2 - 0.02 for y in ys], rt, height=h, color=SERIES_2, label="Retest", zorder=3)
    for y, v in zip(ys, b):
        ax.text(v + 0.2, y + h / 2 + 0.02, str(v), va="center", color=TEXT, fontsize=8)
    for y, v in zip(ys, rt):
        ax.text(v + 0.2, y - h / 2 - 0.02, str(v), va="center", color=TEXT2, fontsize=8)
    ax.set_yticks(ys, ids, color=TEXT)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8, zorder=0)
    ax.set_title("Exceptions by control (retest includes mitigated)", loc="left", color=TEXT, fontsize=12)
    ax.legend(frameon=False, loc="lower right", fontsize=9, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    return path
