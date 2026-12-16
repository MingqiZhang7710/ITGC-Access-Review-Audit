"""Sample sizes and reproducible sample selection.

Sample sizes follow the frequency-based table in rcm/sample_size_guidance.csv. It is a
project-authored table in line with common practice for tests of controls, in the spirit of
the AICPA Audit Guide *Audit Sampling*. Event-driven controls are placed in a frequency band by
their number of occurrences in the period. The table is cross-checked against the
zero-deviation attribute-sampling formula n = ln(1 - confidence) / ln(1 - tolerable rate).
"""
from __future__ import annotations

import csv
import hashlib
import math
import random
from dataclasses import dataclass

from .config import RCM_DIR


@dataclass(frozen=True)
class SampleDecision:
    frequency: str
    population: int
    size: int
    basis: str
    statistical_n: int


def guidance() -> list[dict]:
    with (RCM_DIR / "sample_size_guidance.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def attribute_n(confidence: float, tolerable_rate: float) -> int:
    """Zero-expected-deviation attribute sample size."""
    return math.ceil(math.log(1 - confidence) / math.log(1 - tolerable_rate))


def frequency_for(occurrences: int) -> str:
    for row in guidance():
        if occurrences <= int(row["max_occurrences_per_quarter"]):
            return row["frequency"]
    return "Multiple times per day"


def decide(population: int, *, frequency: str | None = None, higher_risk: bool = False,
           confidence: float = 0.90, tolerable_rate: float = 0.10) -> SampleDecision:
    freq = frequency or frequency_for(population)
    row = next(r for r in guidance() if r["frequency"] == freq)
    size = int(row["sample_size_higher_risk" if higher_risk else "sample_size_lower_risk"])
    stat = attribute_n(confidence, tolerable_rate)
    basis = (f"{freq} control ({population} occurrences in period); "
             f"{'higher' if higher_risk else 'lower'}-risk table value {size}")
    if size >= population:
        size = population
        basis += "; population not larger than the sample, so every item is tested"
    elif freq in ("Daily", "Multiple times per day"):
        basis += (f"; zero-deviation attribute check at {confidence:.0%} confidence and "
                  f"{tolerable_rate:.0%} tolerable deviation gives n = {stat}")
    return SampleDecision(freq, population, size, basis, stat)


def select(items: list, size: int, *, seed: int, label: str, key=lambda x: x) -> list:
    """Select a reproducible random sample. The seed is derived from the lab seed and the test label."""
    ordered = sorted(items, key=key)
    if size >= len(ordered):
        return ordered
    digest = hashlib.sha256(f"{seed}:{label}".encode()).hexdigest()
    rng = random.Random(int(digest[:16], 16))
    return sorted(rng.sample(ordered, size), key=key)


def sample_seed_note(seed: int, label: str) -> str:
    digest = hashlib.sha256(f"{seed}:{label}".encode()).hexdigest()[:16]
    return f"random.Random(int(sha256('{seed}:{label}')[:16], 16)) = seed 0x{digest}"
