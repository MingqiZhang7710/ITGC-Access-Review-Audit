"""Shared structures for control tests."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..config import LabConfig, parse_ts
from ..evidence import EvidenceReader

EFFECTIVE = "Effective"
NOT_EFFECTIVE = "Not effective"
MITIGATED = "Not effective - exception mitigated by compensating control"


@dataclass
class TestResult:
    control_id: str
    workpaper: str
    title: str
    test_type: str
    objective: str
    procedures: list[str]
    attributes: list[tuple[str, str]]          # (code, description)
    population_desc: str
    population_size: int
    sample_size: int | None
    sample_basis: str
    items: list[dict]                          # tested items with attribute results (✓ / X / n/a)
    exceptions: list[dict]                     # rows: item, attribute, detail, severity
    evidence: list[str]                        # export paths cited
    metrics: dict = field(default_factory=dict)
    ipe_notes: list[str] = field(default_factory=list)
    mitigated: list[dict] = field(default_factory=list)
    sample_seed: str = ""

    @property
    def conclusion(self) -> str:
        if self.exceptions:
            return NOT_EFFECTIVE
        if self.mitigated:
            return MITIGATED
        return EFFECTIVE

    @property
    def passed(self) -> bool:
        return self.conclusion == EFFECTIVE


@dataclass
class Context:
    cfg: LabConfig
    ev: EvidenceReader

    @property
    def as_of(self) -> datetime:
        return parse_ts(self.ev.meta["as_of"])

    @property
    def period(self) -> tuple[datetime, datetime]:
        meta = self.ev.meta
        start = parse_ts(meta.get("period_start_ts") or meta["period_start"] + "T00:00:00Z")
        end = parse_ts(meta.get("period_end_ts") or meta["period_end"] + "T23:59:59Z")
        return start, end

    @property
    def change_period(self) -> tuple[datetime, datetime]:
        """The window whose code changes are tested (a live run's change window is minutes long)."""
        meta = self.ev.meta
        if meta.get("change_period_start_ts"):
            return parse_ts(meta["change_period_start_ts"]), parse_ts(meta["change_period_end_ts"])
        return self.period

    @property
    def window(self) -> str:
        return self.ev.meta["window"]

    @property
    def seed(self) -> int:
        return self.cfg.seed

    def t(self, key: str):
        return self.cfg.thresholds[key]


PASS, FAIL, NA = "✓", "X", "n/a"


def mark(ok: bool | None) -> str:
    if ok is None:
        return NA
    return PASS if ok else FAIL


def ts(value: str | None) -> datetime | None:
    return parse_ts(value) if value else None
