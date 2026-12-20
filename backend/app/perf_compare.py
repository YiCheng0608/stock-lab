"""Percentiles and the version regression rule of the performance trend (#1668). Standard library only.

One definition, read by the API's trend (``app.perf_trend``) and by the host tools (``tools/perf/bench.py compare``,
which puts ``backend/`` on ``sys.path``), so the admin page and the pre-deploy check judge the same way. Rules:
docs/ops/PERF_TIMING.md「版本退化檢查」.

- P95 is nearest-rank: of 30 samples the 29th smallest.
- Fewer than ``MIN_SAMPLES`` successful samples: no P95 (``None``), the group is "insufficient".
- A group regressed when the new P95 is above the previous one times ``RATIO`` **and** by more than ``MIN_DELTA_MS``,
  or when it has ``MIN_EXTRA_ERRORS`` or more errors than the previous one. Either side insufficient: not judged.
"""

from __future__ import annotations

import math
import statistics

MIN_SAMPLES = 30
RATIO = 1.20
MIN_DELTA_MS = 50.0
MIN_EXTRA_ERRORS = 1

OK = "ok"
REGRESSED = "regressed"
INSUFFICIENT = "insufficient"


def percentile(values, fraction):
    """Nearest-rank percentile; None for no values."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(1, math.ceil(fraction * len(ordered))) - 1]


def _round(value, digits=1):
    return None if value is None else round(float(value), digits)


def summary(values):
    """Median and P95 (rounded to 0.1) of successful samples; P95 is None below MIN_SAMPLES."""
    values = [v for v in values if v is not None]
    return {
        "median": _round(statistics.median(values)) if values else None,
        "p95": _round(percentile(values, 0.95)) if len(values) >= MIN_SAMPLES else None,
        "n": len(values),
    }


def judge(previous, current):
    """The verdict of CURRENT against PREVIOUS and why.

    Each side is a mapping with ``ok`` (successful samples), ``p95`` (ms or None) and ``errors``. Returns
    ``{"verdict": ok|regressed|insufficient, "reasons": [...]}``; the reasons name the rule that fired.
    """
    if (
        previous is None
        or current is None
        or (previous.get("ok") or 0) < MIN_SAMPLES
        or (current.get("ok") or 0) < MIN_SAMPLES
        or previous.get("p95") is None
        or current.get("p95") is None
    ):
        return {"verdict": INSUFFICIENT, "reasons": []}
    reasons = []
    before, after = float(previous["p95"]), float(current["p95"])
    if after > before * RATIO and after - before > MIN_DELTA_MS:
        reasons.append("p95")
    if (current.get("errors") or 0) - (previous.get("errors") or 0) >= MIN_EXTRA_ERRORS:
        reasons.append("errors")
    return {"verdict": REGRESSED if reasons else OK, "reasons": reasons}
