"""Percentiles and the version regression rule of the performance trend (#1668). Standard library only.

One definition, read by the API's trend (``app.perf_trend``) and by the host tools (``tools/perf/bench.py compare``,
which puts ``backend/`` on ``sys.path``), so the admin page and the pre-deploy check judge the same way. Rules:
docs/ops/PERF_TIMING.md「版本退化檢查」.

- P95 is nearest-rank: of 30 samples the 29th smallest.
- Fewer than ``MIN_SAMPLES`` successful samples: no P95 (``None``), the group is "insufficient".
- A group regressed when its new P95 **and** its new median are each above the previous one times ``RATIO`` **and** by
  more than ``MIN_DELTA_MS`` (#1726: of 30 samples the P95 is the second largest, so one outlier alone moved it past
  the rule; the median moves only when half the samples do), or when it has ``MIN_EXTRA_ERRORS`` or more errors than
  the previous one. Either side insufficient: not judged.
"""

from __future__ import annotations

import math
import statistics

MIN_SAMPLES = 30
RATIO = 1.20
MIN_DELTA_MS = 50.0
MIN_EXTRA_ERRORS = 1
# The statistics that must all cross RATIO and MIN_DELTA_MS for the latency reason (``p95``), recorded in each result.
STATISTICS = ("p95", "median")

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


def _crossed(before, after):
    return after > before * RATIO and after - before > MIN_DELTA_MS


def judge(previous, current):
    """The verdict of CURRENT against PREVIOUS and why.

    Each side is a mapping with ``ok`` (successful samples), ``p95`` and ``median`` (ms or None) and ``errors``.
    Returns ``{"verdict": ok|regressed|insufficient, "reasons": [...]}``; the reasons name the rule that fired:
    ``p95`` when every one of STATISTICS crossed, ``errors`` for the error count.
    """
    if (
        previous is None
        or current is None
        or (previous.get("ok") or 0) < MIN_SAMPLES
        or (current.get("ok") or 0) < MIN_SAMPLES
        or any(
            side.get(name) is None
            for side in (previous, current)
            for name in STATISTICS
        )
    ):
        return {"verdict": INSUFFICIENT, "reasons": []}
    reasons = []
    if all(
        _crossed(float(previous[name]), float(current[name])) for name in STATISTICS
    ):
        reasons.append("p95")
    if (current.get("errors") or 0) - (previous.get("errors") or 0) >= MIN_EXTRA_ERRORS:
        reasons.append("errors")
    return {"verdict": REGRESSED if reasons else OK, "reasons": reasons}
