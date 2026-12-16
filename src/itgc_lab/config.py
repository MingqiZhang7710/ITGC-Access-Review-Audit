"""Lab configuration and the paths shared by every module."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RCM_DIR = REPO_ROOT / "rcm"
CONFIG_PATH = REPO_ROOT / "config" / "lab.toml"


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (with Z or offset) into an aware UTC datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Window:
    """One test window: the period whose activity is tested and the snapshot time."""

    label: str            # "baseline" or "retest"
    start: date
    end: date
    as_of: datetime


@dataclass
class LabConfig:
    company: dict
    engagement: dict
    thresholds: dict
    sampling: dict
    baseline: Window
    retest: Window
    remediation_date: date
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def seed(self) -> int:
        return int(self.engagement["seed"])

    @property
    def domain(self) -> str:
        return self.company["domain"]


def load_config(path: Path = CONFIG_PATH, *, live_as_of: datetime | None = None) -> LabConfig:
    """Load lab.toml. With live_as_of the baseline quarter is the calendar quarter of that date."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    sim = raw["simulated"]
    if live_as_of is None:
        baseline = Window("baseline", date.fromisoformat(sim["period_start"]),
                          date.fromisoformat(sim["period_end"]), parse_ts(sim["as_of"]))
        retest = Window("retest", date.fromisoformat(sim["retest_start"]),
                        date.fromisoformat(sim["retest_end"]), parse_ts(sim["retest_as_of"]))
        remediation = date.fromisoformat(sim["remediation_date"])
    else:
        q_start_month = 3 * ((live_as_of.month - 1) // 3) + 1
        start = date(live_as_of.year, q_start_month, 1)
        baseline = Window("baseline", start, live_as_of.date(), live_as_of)
        # Live retest windows are set at run time from the actual remediation timestamp.
        retest = Window("retest", live_as_of.date(), live_as_of.date(), live_as_of)
        remediation = live_as_of.date()
    return LabConfig(raw["company"], raw["engagement"], raw["thresholds"], raw["sampling"],
                     baseline, retest, remediation, raw)
