"""短線池 ``short_pool_v1`` (Issue #1229): compute and store.

The spec is ``docs/spec/short_pool.md``; the rules are written there once and
only summarised here.  The short pool is the short list's (#1231) source: a
pool like the candidate pool (``app.candidate_pool``), stored in the same
tables under its own ``version``, drawn from a narrower universe.

- **Universe**: active ``stock``/``ipo`` with a bar volume on each of the last
  20 TAIEX sessions and a mean ≥ 5,000 lots (a missing day leaves no mean,
  never read as 0): ``candidate_pool.liquid_ids`` under the short config.
- **Evening** (the daily's ``short_pool`` step, after ``candidate_pool``): the
  union of five sources inside the universe, ``hot_theme`` and
  ``theme_rising`` through the candidate pool's own functions, and
  ``volume_up``, ``breakout20``, ``chips_top20``; at most ``evening_cap`` (60)
  selected and ``theme_cap`` (4) per theme, in candidate_pool_v1's tiers and
  order (no reserves).
- **Morning** (the 08:20 ``preopen`` job, after the candidate pool's morning):
  the universe's stocks named by the news collected after the evening run
  (``candidate_pool.morning_entries`` under the short config).
- **Written once**, as the candidate pool.  The candidate pool's readers read
  only ``CANDIDATE_POOL_VERSIONS``, never this version.

Nothing here is a buy or sell signal.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from .candidate_pool import (
    EVENING,
    MORNING,
    CandidatePoolRun,
    Context,
    Entry,
    Hit,
    PoolConfig,
    _bar_hit,
    _merge,
    _unsaved,
    _write,
    build_context,
    chips_hits,
    compute_morning,
    hot_theme_hits,
    select_entries,
    stored_run,
    theme_rising_hits,
)
from .clock import utcnow

SHORT_POOL_VERSION = "short_pool_v1"
SHORT_POOL_VERSIONS = (SHORT_POOL_VERSION,)
SPEC = "docs/spec/short_pool.md"

# Tiers as in candidate_pool_v1 (#1003 AC-3 §3): the theme sources 3, the
# market ones 5; the morning's news 5, ordered by its news count.
SHORT_SOURCE_TIERS: dict[str, int] = {
    "hot_theme": 3,
    "theme_rising": 3,
    "volume_up": 5,
    "breakout20": 5,
    "chips_top20": 5,
    "morning_news": 5,
}
SHORT_SOURCES = tuple(SHORT_SOURCE_TIERS)

# The settings this pool reads, stored in ``config_json``.
CONFIG_KEYS = (
    "evening_cap",
    "morning_cap",
    "theme_cap",
    "liquidity_days",
    "min_average_lots",
    "hot_theme_top",
    "hot_theme_news_ratio",
    "hot_theme_members",
    "theme_rising_sessions",
    "theme_rising_min_gain",
    "theme_rising_top",
    "theme_rising_members",
    "volume_ratio",
    "breakout_sessions",
    "chips_sessions",
    "chips_top",
    "morning_theme_members",
)


@dataclass(frozen=True)
class ShortPoolConfig(PoolConfig):
    """The candidate pool's settings with the short pool's values.

    A ``PoolConfig``, so the candidate pool's functions read it as their own:
    ``min_average_lots`` makes their "liquid" this pool's universe."""

    evening_cap: int = 60
    morning_cap: int = 10
    theme_cap: int = 4
    # candidate_pool_v1's walk: no slots kept for a tier.
    market_reserve: int = 0
    tier4_reserve: int = 0
    min_average_lots: float = 5000.0
    # volume_up: T's volume over the prior 20 sessions' mean, and a red bar.
    volume_ratio: float = 1.5
    chips_top: int = 20
    # breakout20: T's close above the highest high of the prior sessions.
    breakout_sessions: int = 20

    def as_json(self) -> dict[str, Any]:
        return {
            "version": SHORT_POOL_VERSION,
            "spec": SPEC,
            "tiers": dict(SHORT_SOURCE_TIERS),
            **{key: getattr(self, key) for key in CONFIG_KEYS},
        }


DEFAULT_SHORT_CONFIG = ShortPoolConfig()


def _renamed(pairs: Sequence[tuple[int, Hit]], source: str) -> list[tuple[int, Hit]]:
    return [
        (instrument_id, replace(hit, source=source)) for instrument_id, hit in pairs
    ]


def volume_up_hits(ctx: Context) -> list[tuple[int, Hit]]:
    """Universe stocks whose volume ratio is ≥ ``volume_ratio`` on a red bar
    (close > open)."""

    hits: list[tuple[int, Hit]] = []
    for instrument_id in sorted(ctx.liquid):
        features = ctx.features.get(instrument_id) or {}
        ratio = features.get("volume_ratio")
        if (
            ratio is not None
            and ratio >= ctx.config.volume_ratio
            and features.get("is_red")
        ):
            hits.append(
                (
                    instrument_id,
                    _bar_hit(ctx, "volume_up", instrument_id, {"volume_ratio": ratio}),
                )
            )
    return hits


def breakout_hits(ctx: Context) -> list[tuple[int, Hit]]:
    """Universe stocks closing above the highest high of the prior
    ``breakout_sessions`` sessions (a missing high reads the close, as
    near_high_240; a session with neither leaves no value)."""

    count = ctx.config.breakout_sessions  # type: ignore[attr-defined]
    hits: list[tuple[int, Hit]] = []
    for instrument_id in sorted(ctx.liquid):
        bars = ctx.bars.get(instrument_id)
        if bars is None or bars.close[-1] is None or len(bars.close) < count + 1:
            continue
        prior = [
            high if high is not None else close
            for high, close in zip(
                bars.high[-count - 1 : -1], bars.close[-count - 1 : -1]
            )
        ]
        if any(value is None for value in prior):
            continue
        top = max(prior)  # type: ignore[type-var]
        if bars.close[-1] > top:
            hits.append(
                (
                    instrument_id,
                    _bar_hit(
                        ctx,
                        "breakout20",
                        instrument_id,
                        {"close": bars.close[-1], "prior_high": top},
                    ),
                )
            )
    return hits


def evening_entries(
    db: Session, day: date, config: ShortPoolConfig
) -> tuple[Context, list[Entry]]:
    """The five sources' hits on ``day`` merged per stock (not yet ranked)."""

    ctx = build_context(db, day, config, ())
    pairs: list[tuple[int, Hit]] = []
    pairs += hot_theme_hits(db, ctx)
    pairs += theme_rising_hits(db, ctx)
    pairs += volume_up_hits(ctx)
    pairs += breakout_hits(ctx)
    pairs += _renamed(chips_hits(ctx, ctx.ratios), "chips_top20")
    return ctx, _merge(db, ctx, pairs, SHORT_SOURCE_TIERS)


def compute_evening(
    db: Session,
    day: date,
    config: ShortPoolConfig | None = None,
    *,
    write: bool = True,
) -> tuple[CandidatePoolRun, bool]:
    """``day``'s evening short pool and whether this call wrote it; a stored
    run is returned as it is, ``write=False`` computes without writing."""

    config = config or DEFAULT_SHORT_CONFIG
    stored = stored_run(db, day, EVENING, SHORT_POOL_VERSIONS)
    if stored is not None:
        return stored, False
    computed_at = utcnow()
    ctx, entries = evening_entries(db, day, config)
    entries = select_entries(entries, config.evening_cap, config.theme_cap)
    summary = {
        "inputs": dict(sorted(ctx.status.items())),
        "universe": len(ctx.liquid),
    }
    if not write:
        return _unsaved(
            day,
            EVENING,
            entries,
            config.evening_cap,
            config,
            computed_at,
            summary,
            version=SHORT_POOL_VERSION,
            sources=SHORT_SOURCES,
        ), False
    return (
        _write(
            db,
            day,
            EVENING,
            entries,
            cap=config.evening_cap,
            config=config,
            computed_at=computed_at,
            summary=summary,
            version=SHORT_POOL_VERSION,
            sources=SHORT_SOURCES,
        ),
        True,
    )


def compute_short_morning(
    db: Session,
    day: date,
    checked_at: datetime,
    config: ShortPoolConfig | None = None,
    *,
    write: bool = True,
) -> tuple[CandidatePoolRun | None, bool]:
    """The morning short pool of ``day`` at ``checked_at`` (UTC-naive): the
    candidate pool's morning rules on this pool's universe and evening run."""

    return compute_morning(
        db,
        day,
        checked_at,
        config or DEFAULT_SHORT_CONFIG,
        write=write,
        versions=SHORT_POOL_VERSIONS,
        sources=SHORT_SOURCES,
    )


__all__ = [
    "DEFAULT_SHORT_CONFIG",
    "EVENING",
    "MORNING",
    "SHORT_POOL_VERSION",
    "SHORT_POOL_VERSIONS",
    "SHORT_SOURCES",
    "SHORT_SOURCE_TIERS",
    "ShortPoolConfig",
    "breakout_hits",
    "compute_evening",
    "compute_short_morning",
    "evening_entries",
    "volume_up_hits",
]
