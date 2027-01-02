from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sqlalchemy import Engine, inspect, text

from .config import ALEMBIC_CONFIG_PATH
from .domain import (
    INSTITUTIONAL_FLOW_FORMULA_V1,
    INSTITUTIONAL_FLOW_FORMULA_V2,
    INSTITUTIONAL_FLOW_FORMULAS,
)
from .market_bar_migration import upgrade_market_bars
from .news_json_defaults import ensure_news_json_server_defaults
from .portfolio_share_migration import ensure_portfolio_share_integer
from .settlement_identity_migration import (
    preflight_settlement_identity,
    rebuild_settlement_identity,
)
from .instrument_identity_migration import (
    check_sqlite_migration_integrity,
    preflight_instrument_identity,
    rebuild_instrument_identity,
)


_ADDITIVE_COLUMNS: dict[str, dict[str, str]] = {
    "instruments": {
        "exchange": "VARCHAR(20) NOT NULL DEFAULT 'TWSE'",
        "industry": "VARCHAR(120)",
    },
    "market_bars": {
        "raw_payload_id": "INTEGER REFERENCES raw_payloads(id)",
        "is_suspended": "BOOLEAN NOT NULL DEFAULT 0",
        "turnover_status": "VARCHAR(20) NOT NULL DEFAULT 'unknown'",
        "turnover_reason": "VARCHAR(40)",
        # 0045: the official trade count (Issue #1094).
        "trade_count": "INTEGER",
    },
    "chip_snapshots": {
        "raw_payload_id": "INTEGER REFERENCES raw_payloads(id)",
        # 0021: per-group provenance (Issue #395).
        "institutional_source": "VARCHAR(40)",
        "institutional_raw_payload_id": "INTEGER REFERENCES raw_payloads(id)",
        "institutional_data_as_of": "DATETIME",
        "institutional_collected_at": "DATETIME",
        "margin_source": "VARCHAR(40)",
        "margin_raw_payload_id": "INTEGER REFERENCES raw_payloads(id)",
        "margin_data_as_of": "DATETIME",
        "margin_collected_at": "DATETIME",
    },
    "tracking_plans": {
        # 0054: the AI list pick an ai_list plan copies (Issue #1148).
        "ai_list_pick_id": "INTEGER REFERENCES ai_list_picks(id)",
    },
    # 0055: which AI list a row is; the stored ai_list_v1 rows are hold (#1230).
    "ai_list_readings": {
        "list_kind": "VARCHAR(10) NOT NULL DEFAULT 'hold'",
    },
    "ai_list_picks": {
        "list_kind": "VARCHAR(10) NOT NULL DEFAULT 'hold'",
    },
    "group_daily_scores": {
        "relative_return_1d": "FLOAT",
        "relative_return_5d": "FLOAT",
        "relative_return_20d": "FLOAT",
    },
    "strategy_versions": {
        "canonical_config_snapshot": "JSON NOT NULL DEFAULT '{}'",
    },
    "quarterly_statements": {
        # 0050: current investments, interest-bearing debt and net income (#1140).
        "st_inv_fvtpl": "FLOAT",
        "st_inv_fvoci": "FLOAT",
        "st_inv_amortised": "FLOAT",
        "st_inv_afs": "FLOAT",
        "st_inv_htm": "FLOAT",
        "st_inv_no_active_market": "FLOAT",
        "st_inv_at_cost": "FLOAT",
        "other_current_financial_assets": "FLOAT",
        "short_term_borrowings": "FLOAT",
        "short_term_bills_payable": "FLOAT",
        "long_term_current_portion": "FLOAT",
        "bonds_payable_noncurrent": "FLOAT",
        "long_term_borrowings": "FLOAT",
        "lease_liabilities_current": "FLOAT",
        "lease_liabilities_noncurrent": "FLOAT",
        "net_income_ytd": "FLOAT",
        "net_income_parent_ytd": "FLOAT",
        # 0056: operating expense lines, depreciation and amortisation (#1257).
        "rd_expense_ytd": "FLOAT",
        "selling_expense_ytd": "FLOAT",
        "admin_expense_ytd": "FLOAT",
        "ecl_operating_ytd": "FLOAT",
        "operating_expense_ytd": "FLOAT",
        "depreciation_ytd": "FLOAT",
        "amortisation_ytd": "FLOAT",
        # 0066: working capital lines (#1381).
        "current_tax_liabilities": "FLOAT",
        "accounts_payable": "FLOAT",
        "notes_payable": "FLOAT",
        "notes_receivable": "FLOAT",
        # 0073: contract liabilities and advance receipts (#1456).
        "contract_liabilities_current": "FLOAT",
        "contract_liabilities_noncurrent": "FLOAT",
        "advance_receipts": "FLOAT",
        # 0074: property, plant and equipment, and investment property (#1463).
        "ppe": "FLOAT",
        "investment_property": "FLOAT",
    },
    "signals": {
        "earliest_execution_date": "DATE",
        "execution_date": "DATE",
        "execution_price": "FLOAT",
        "data_quality": "VARCHAR(30) NOT NULL DEFAULT 'complete'",
        "rule_evidence_json": "JSON NOT NULL DEFAULT '{}'",
    },
    "signal_evaluations": {
        "execution_date": "DATE",
        "execution_price": "FLOAT",
        "adjusted_ohlc_json": "JSON",
        "corporate_action_applied": "BOOLEAN",
        "suspended": "BOOLEAN",
        "comparable": "BOOLEAN",
        "trigger_order": "VARCHAR(40)",
        "data_quality": "VARCHAR(30) NOT NULL DEFAULT 'complete'",
    },
    "signal_settlements": {
        "horizon": "INTEGER NOT NULL DEFAULT 20",
        "execution_date": "DATE",
        "execution_price": "FLOAT",
        "comparable": "BOOLEAN",
        "data_quality": "VARCHAR(30) NOT NULL DEFAULT 'complete'",
    },
    "ingestion_runs": {
        "request_key": "VARCHAR(180)",
        "data_as_of": "VARCHAR(80)",
        "metadata_json": "JSON NOT NULL DEFAULT '{}'",
        "updated_at": "DATETIME",
    },
    "theme_groups": {
        "display_name_zh": "VARCHAR(120)",
        "display_description_zh": "TEXT",
        "display_category": "VARCHAR(40)",
        "name_source": "VARCHAR(500)",
        "name_status": "VARCHAR(30) NOT NULL DEFAULT 'pending'",
    },
    "news_items": {
        "event_date": "DATE",
        "time_basis": "VARCHAR(20) NOT NULL DEFAULT 'unverified'",
        "time_precision": "VARCHAR(20) NOT NULL DEFAULT 'none'",
        "time_consistency": "VARCHAR(20) NOT NULL DEFAULT 'verified'",
        "display_time": "DATETIME",
    },
}


def _column_names(connection, table_name: str) -> set[str]:
    return {column["name"] for column in inspect(connection).get_columns(table_name)}


def _has_unique_columns(connection, table_name: str, expected: tuple[str, ...]) -> bool:
    inspector = inspect(connection)
    expected_set = tuple(expected)
    for constraint in inspector.get_unique_constraints(table_name):
        if tuple(constraint.get("column_names") or ()) == expected_set:
            return True
    for index in inspector.get_indexes(table_name):
        if (
            index.get("unique")
            and tuple(index.get("column_names") or ()) == expected_set
        ):
            return True
    return False


def _ensure_request_key_index(connection) -> None:
    if not inspect(connection).has_table("ingestion_runs"):
        return
    if _has_unique_columns(connection, "ingestion_runs", ("request_key",)):
        return
    # Legacy rows have NULL request keys.  A partial unique index preserves
    # those rows while making retries/concurrent workers idempotent for the
    # non-null request key used by the official collector.
    connection.execute(
        text(
            'CREATE UNIQUE INDEX IF NOT EXISTS "ix_ingestion_runs_request_key" '
            'ON "ingestion_runs" ("request_key") WHERE "request_key" IS NOT NULL'
        )
    )


def _rebuild_instruments_if_needed(connection) -> None:
    rebuild_instrument_identity(connection)


def _rebuild_signal_settlements_if_needed(connection) -> None:
    rebuild_settlement_identity(connection)


_PLANS_SCRATCH = "tracking_plans__ai_list_rebuild"


def _rebuild_tracking_plans_if_needed(connection) -> None:
    """0054 (#1148) without Alembic: ``tracking_plans.signal_id`` nullable.

    SQLite drops NOT NULL only by rebuilding the table: the model's definition
    is made under a scratch name, every row is copied unchanged (the columns
    both have; ``ai_list_pick_id`` was added above, so the copy keeps it), the
    old table is dropped and the scratch one renamed, then the model's indexes
    (with ``uq_tracking_plan_open_signal``'s ``WHERE``) are made again.  The
    caller runs it with foreign keys off, as the other rebuilds here.
    """

    from sqlalchemy.schema import CreateTable

    from .db import Base

    if connection.dialect.name != "sqlite":
        return
    if not inspect(connection).has_table("tracking_plans"):
        return
    info = connection.exec_driver_sql('PRAGMA table_info("tracking_plans")').all()
    signal = next((row for row in info if row[1] == "signal_id"), None)
    model = Base.metadata.tables["tracking_plans"]
    if signal is None or not signal[3]:
        # Rebuilt already (or made by create_all): only a missing index is made.
        for index in model.indexes:
            index.create(connection, checkfirst=True)
        return
    ddl = str(CreateTable(model).compile(dialect=connection.dialect)).strip()
    prefix = "CREATE TABLE tracking_plans ("
    if not ddl.startswith(prefix):
        raise RuntimeError("cannot rebuild tracking_plans: unexpected model DDL")
    connection.exec_driver_sql(
        f'CREATE TABLE "{_PLANS_SCRATCH}" (' + ddl[len(prefix) :]
    )
    names = [row[1] for row in info if row[1] in model.columns]
    columns = ", ".join(f'"{name}"' for name in names)
    connection.exec_driver_sql(
        f'INSERT INTO "{_PLANS_SCRATCH}" ({columns}) '
        f'SELECT {columns} FROM "tracking_plans"'
    )
    connection.exec_driver_sql('DROP TABLE "tracking_plans"')
    connection.exec_driver_sql(
        f'ALTER TABLE "{_PLANS_SCRATCH}" RENAME TO "tracking_plans"'
    )
    for index in model.indexes:
        index.create(connection)


STRATEGY_FORMULA_REVISION = "0009_strategy_formula_version"
UNCLASSIFIED_FORMULA_PREFIX = "unclassified/"
_STRATEGY_TABLE = "strategy_versions"
_STRATEGY_SCRATCH = "strategy_versions__formula_rebuild"
# Canonical snapshots shipped before the v2 institutional-flow formula
# (backend/app/domain.py at 7d9fa0e^, identical to the reviewed baseline).  The
# key is the SHA-256 of json.dumps(snapshot, sort_keys=True, separators=(",", ":")).
# The list is closed: undeclared content that is not one of these stays
# unclassified instead of being guessed as v1.
_PRE_V2_CANONICAL_DIGESTS = {
    "a68f4f98f319e387e4de71c37e4fc16c225b4406c20a189f7bfdc1515e84b7cd": (
        "breakout_v1",
        "1.0.0",
    ),
    "03998a93820a3c132110d41e2496f5a94a8a7f556774cb80be23e549d4788eff": (
        "pullback_v1",
        "1.0.0",
    ),
    "36cd82a287b2b8878c2b6efa165493ccf86b861e59dc35ffd858871c8f5c694e": (
        "hot_group_v1",
        "1.0.0",
    ),
}
_STRATEGY_LEGACY_COLUMNS = {
    "id",
    "name",
    "version",
    "kind",
    "config_json",
    "active",
    "created_at",
}
_STRATEGY_REBUILD_DDL = (
    f'CREATE TABLE "{_STRATEGY_SCRATCH}" ('
    "id INTEGER NOT NULL, "
    "name VARCHAR(60) NOT NULL, "
    "version VARCHAR(30) NOT NULL, "
    "formula_version VARCHAR(80) DEFAULT 'unclassified/unspecified' NOT NULL, "
    "kind VARCHAR(30) NOT NULL, "
    "config_json JSON NOT NULL, "
    "canonical_config_snapshot JSON DEFAULT '{}' NOT NULL, "
    "active BOOLEAN NOT NULL, "
    "created_at DATETIME NOT NULL, "
    "PRIMARY KEY (id), "
    "CONSTRAINT uq_strategy_version UNIQUE (name, version, formula_version))"
)


def _strategy_error(reason: str) -> RuntimeError:
    return RuntimeError(f"cannot migrate strategy_versions: {reason}")


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _stored_json(value):
    """Parse a stored JSON column; ``(False, None)`` when it is not valid JSON."""

    if value is None:
        return False, None
    try:
        return True, json.loads(value)
    except (TypeError, ValueError):
        return False, None


def _declared_formulas(snapshot: dict) -> list:
    """Formula identities a snapshot declares, from the two known locations."""

    declared = []
    confirmations = snapshot.get("confirmations")
    flow = (
        confirmations.get("institutional_flow")
        if isinstance(confirmations, dict)
        else None
    )
    if isinstance(flow, dict) and "formula_version" in flow:
        declared.append(flow["formula_version"])
    components = snapshot.get("components")
    flow = (
        components.get("institutional_flow") if isinstance(components, dict) else None
    )
    formula = flow.get("formula") if isinstance(flow, dict) else None
    if isinstance(formula, dict) and "formula_version" in formula:
        declared.append(formula["formula_version"])
    return declared


def classify_strategy_formula(
    name, version, config_json, canonical_config_snapshot
) -> str:
    """Return a stored row's formula identity, or a named ``unclassified/<reason>``.

    Known formula values are taken from the snapshot itself; a snapshot without
    one is v1 only when it is byte-for-byte (canonical JSON) a pre-v2 canonical
    snapshot under its own name and version.  Nothing else is guessed.
    """

    config_ok, config = _stored_json(config_json)
    snapshot_ok, snapshot = _stored_json(canonical_config_snapshot)
    if not config_ok or not snapshot_ok:
        return UNCLASSIFIED_FORMULA_PREFIX + "invalid_json"
    if not snapshot:
        return UNCLASSIFIED_FORMULA_PREFIX + "empty_snapshot"
    if not isinstance(snapshot, dict) or not isinstance(config, dict):
        return UNCLASSIFIED_FORMULA_PREFIX + "invalid_json"
    if _canonical_json(config) != _canonical_json(snapshot):
        return UNCLASSIFIED_FORMULA_PREFIX + "config_snapshot_mismatch"
    declared = _declared_formulas(snapshot)
    if declared:
        first = declared[0]
        if (
            isinstance(first, str)
            and first in INSTITUTIONAL_FLOW_FORMULAS
            and all(isinstance(value, str) and value == first for value in declared)
        ):
            return first
        return UNCLASSIFIED_FORMULA_PREFIX + "unknown_formula_version"
    digest = hashlib.sha256(_canonical_json(snapshot).encode("utf-8")).hexdigest()
    if _PRE_V2_CANONICAL_DIGESTS.get(digest) == (name, version):
        return INSTITUTIONAL_FLOW_FORMULA_V1
    return UNCLASSIFIED_FORMULA_PREFIX + "unrecognized_snapshot"


def _strategy_formula_state(connection) -> str:
    """Read-only gate: ``absent``, ``legacy`` (unique name+version) or ``current``."""

    if any(
        name.lower() == _STRATEGY_TABLE or name.lower().startswith(_STRATEGY_SCRATCH)
        for (name,) in connection.exec_driver_sql("SELECT name FROM temp.sqlite_schema")
    ):
        raise _strategy_error("unsupported TEMP shadow object")
    objects = connection.exec_driver_sql(
        "SELECT type, name FROM main.sqlite_schema"
    ).all()
    if any(name.lower().startswith(_STRATEGY_SCRATCH) for _, name in objects):
        raise _strategy_error("occupied scratch object; manual recovery required")
    table = next(
        (kind for kind, name in objects if name.lower() == _STRATEGY_TABLE), None
    )
    if table is None:
        return "absent"
    if table != "table":
        raise _strategy_error(f"strategy_versions is a {table}, not a table")
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            f'PRAGMA main.table_xinfo("{_STRATEGY_TABLE}")'
        )
    }
    keys = set()
    for index in connection.exec_driver_sql(
        f'PRAGMA main.index_list("{_STRATEGY_TABLE}")'
    ):
        if not index[2]:
            continue
        parts = [
            row
            for row in connection.exec_driver_sql(
                f'PRAGMA main.index_xinfo("{index[1]}")'
            )
            if row[5]
        ]
        if index[4] or any(row[2] is None for row in parts):
            raise _strategy_error("partial or expression unique index")
        keys.add(tuple(row[2] for row in parts))
    identity = {
        key for key in keys if {"name", "version", "formula_version"}.intersection(key)
    }
    if "formula_version" in columns:
        if identity != {("name", "version", "formula_version")}:
            raise _strategy_error(
                "formula_version exists but the unique identity is not (name, version, formula_version)"
            )
        return "current"
    if identity != {("name", "version")}:
        raise _strategy_error("legacy table lacks the unique identity (name, version)")
    if not _STRATEGY_LEGACY_COLUMNS.issubset(
        columns
    ) or columns - _STRATEGY_LEGACY_COLUMNS - {"canonical_config_snapshot"}:
        raise _strategy_error("unsupported legacy columns")
    for kind, name, owner, body in connection.exec_driver_sql(
        "SELECT type, name, tbl_name, sql FROM main.sqlite_schema WHERE type IN ('trigger', 'view')"
    ):
        if owner.lower() == _STRATEGY_TABLE or _STRATEGY_TABLE in (body or "").lower():
            raise _strategy_error(f"unsupported dependent {kind} {name}")
    return "legacy"


SCHEDULE_RUNS_REVISION = "0011_schedule_runs"


def ensure_strategy_formula_version(connection) -> bool:
    """Add ``strategy_versions.formula_version`` and widen the unique identity.

    Every legacy row is kept with its id, version, config and snapshot untouched;
    only the new column is filled (a known formula, or ``unclassified/<reason>``)
    and rows that are not the current v2 formula are deactivated.  Returns False
    when there is nothing to do, so a repeat run changes nothing.  SQLite only
    (the application database); the caller owns the transaction, the marker row
    and turning ``PRAGMA foreign_keys`` off, as for the other table rebuilds.
    """

    if connection.dialect.name != "sqlite":
        return False
    if _strategy_formula_state(connection) != "legacy":
        return False
    if int(connection.exec_driver_sql("PRAGMA foreign_keys").scalar() or 0):
        raise _strategy_error(
            "requires PRAGMA foreign_keys=OFF, owned by the migration runner"
        )
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            f'PRAGMA main.table_xinfo("{_STRATEGY_TABLE}")'
        )
    }
    snapshot_column = (
        '"canonical_config_snapshot"'
        if "canonical_config_snapshot" in columns
        else "'{}'"
    )
    legacy = connection.exec_driver_sql(
        'SELECT "id", "name", "version", "kind", "config_json", '
        + snapshot_column
        + ', "active", "created_at" '
        f'FROM "{_STRATEGY_TABLE}" ORDER BY "id"'
    ).all()
    connection.exec_driver_sql(_STRATEGY_REBUILD_DDL)
    migrated = []
    for row_id, name, version, kind, config, snapshot, active, created_at in legacy:
        formula = classify_strategy_formula(name, version, config, snapshot)
        migrated.append(
            (
                row_id,
                name,
                version,
                formula,
                kind,
                config,
                snapshot,
                active if formula == INSTITUTIONAL_FLOW_FORMULA_V2 else 0,
                created_at,
            )
        )
    if migrated:
        connection.exec_driver_sql(
            f'INSERT INTO "{_STRATEGY_SCRATCH}" '
            "(id, name, version, formula_version, kind, config_json, canonical_config_snapshot, active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            migrated,
        )
    connection.exec_driver_sql(f'DROP TABLE "{_STRATEGY_TABLE}"')
    connection.exec_driver_sql(
        f'ALTER TABLE "{_STRATEGY_SCRATCH}" RENAME TO "{_STRATEGY_TABLE}"'
    )
    connection.exec_driver_sql(
        f'CREATE INDEX "ix_strategy_versions_name" ON "{_STRATEGY_TABLE}" ("name")'
    )
    kept = [
        row[0]
        for row in connection.exec_driver_sql(
            f'SELECT "id" FROM "{_STRATEGY_TABLE}" ORDER BY "id"'
        )
    ]
    if (
        kept != [row[0] for row in legacy]
        or _strategy_formula_state(connection) != "current"
    ):
        raise _strategy_error("post-rebuild identity mismatch")
    if inspect(connection).has_table("signals") and connection.exec_driver_sql(
        'PRAGMA foreign_key_check("signals")'
    ).fetchmany(1):
        raise _strategy_error("post-rebuild foreign-key violation from signals")
    return True


# (table, index, columns).  Two of a table may chain (instrument_id, then
# (instrument_id, date)); both are covered by the table's unique identity.
REDUNDANT_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("instruments", "ix_instruments_exchange", ("exchange",)),
    ("group_memberships", "ix_group_memberships_group_id", ("group_id",)),
    ("market_bars", "ix_market_bars_instrument_id", ("instrument_id",)),
    (
        "market_bars",
        "ix_market_bar_instrument_date",
        ("instrument_id", "trading_date"),
    ),
    ("chip_snapshots", "ix_chip_snapshots_instrument_id", ("instrument_id",)),
    (
        "chip_snapshots",
        "ix_chip_snapshot_instrument_date",
        ("instrument_id", "trading_date"),
    ),
    (
        "insider_transfer_declarations",
        "ix_insider_transfer_declarations_raw_payload_id",
        ("raw_payload_id",),
    ),
    ("fund_holdings", "ix_fund_holdings_period", ("period",)),
    ("fund_flows_monthly", "ix_fund_flows_monthly_period", ("period",)),
    (
        "technical_features",
        "ix_technical_features_instrument_id",
        ("instrument_id",),
    ),
    ("group_daily_scores", "ix_group_daily_scores_group_id", ("group_id",)),
    (
        "group_daily_score_archive",
        "ix_group_daily_score_archive_group_id",
        ("group_id",),
    ),
    ("strategy_versions", "ix_strategy_versions_name", ("name",)),
    ("signals", "ix_signals_instrument_id", ("instrument_id",)),
    ("signal_evaluations", "ix_signal_evaluations_signal_id", ("signal_id",)),
    ("signal_settlements", "ix_signal_settlements_signal_id", ("signal_id",)),
    ("ingestion_runs", "ix_ingestion_runs_run_type", ("run_type",)),
    (
        "corporate_actions",
        "ix_corporate_actions_instrument_id",
        ("instrument_id",),
    ),
    (
        "corporate_actions",
        "ix_corporate_action_instrument_date",
        ("instrument_id", "action_date"),
    ),
    (
        "fundamental_snapshots",
        "ix_fundamental_snapshots_instrument_id",
        ("instrument_id",),
    ),
    (
        "fundamental_snapshots",
        "ix_fundamental_instrument_period",
        ("instrument_id", "period_end"),
    ),
    (
        "financial_report_filings",
        "ix_financial_report_filings_instrument_id",
        ("instrument_id",),
    ),
    ("events", "ix_events_instrument_id", ("instrument_id",)),
    ("events", "ix_event_instrument_date", ("instrument_id", "event_date")),
    ("news_items", "ix_news_items_collected_at", ("collected_at",)),
    # Same column as ix_news_event (0004), which stays.
    ("news_items", "ix_news_items_event_id", ("event_id",)),
    ("data_quality", "ix_data_quality_entity_type", ("entity_type",)),
    ("data_quality", "ix_data_quality_entity", ("entity_type", "entity_key")),
    (
        "schedule_run_steps",
        "ix_schedule_run_steps_schedule_run_id",
        ("schedule_run_id",),
    ),
    (
        "news_llm_results",
        "ix_news_llm_results_news_item_id",
        ("news_item_id",),
    ),
    ("candidate_runs", "ix_candidate_runs_trading_date", ("trading_date",)),
    ("daily_candidates", "ix_daily_candidates_trading_date", ("trading_date",)),
    (
        "preopen_news_checks",
        "ix_preopen_news_checks_list_date",
        ("list_date",),
    ),
    (
        "candidate_llm_notes",
        "ix_candidate_llm_notes_daily_candidate_id",
        ("daily_candidate_id",),
    ),
    ("tracking_plan_sessions", "ix_tracking_plan_sessions_plan_id", ("plan_id",)),
    ("strategy_levels", "ix_strategy_levels_signal_id", ("signal_id",)),
    (
        "action_tier_snapshots",
        "ix_action_tier_snapshots_trading_date",
        ("trading_date",),
    ),
    ("mainstream_runs", "ix_mainstream_runs_trading_date", ("trading_date",)),
    ("mainstream_items", "ix_mainstream_items_trading_date", ("trading_date",)),
    (
        "strategy_list_runs",
        "ix_strategy_list_runs_trading_date",
        ("trading_date",),
    ),
    (
        "strategy_list_items",
        "ix_strategy_list_items_trading_date",
        ("trading_date",),
    ),
    ("theme_heat_runs", "ix_theme_heat_runs_trading_date", ("trading_date",)),
    ("theme_heat_scores", "ix_theme_heat_scores_trading_date", ("trading_date",)),
    (
        "theme_cluster_runs",
        "ix_theme_cluster_runs_trading_date",
        ("trading_date",),
    ),
    (
        "theme_cluster_members",
        "ix_theme_cluster_members_trading_date",
        ("trading_date",),
    ),
    (
        "candidate_pool_runs",
        "ix_candidate_pool_runs_trading_date",
        ("trading_date",),
    ),
    ("candidate_pool_items", "ix_candidate_pool_items_run_id", ("run_id",)),
    (
        "premarket_ai_readings",
        "ix_premarket_ai_readings_session_date",
        ("session_date",),
    ),
    (
        "premarket_ai_stocks",
        "ix_premarket_ai_stocks_reading_id",
        ("reading_id",),
    ),
    (
        "premarket_ai_scores",
        "ix_premarket_ai_scores_reading_id",
        ("reading_id",),
    ),
    (
        "ai_list_readings",
        "ix_ai_list_readings_session_date",
        ("session_date",),
    ),
    ("ai_list_picks", "ix_ai_list_picks_reading_id", ("reading_id",)),
    ("ai_list_scores", "ix_ai_list_scores_reading_id", ("reading_id",)),
)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _indexes(connection, table: str) -> dict[str, tuple[bool, bool, tuple]]:
    """Name -> (unique, partial, columns) of each index of ``table``.

    An expression column reads as ``None``, so it never matches a column name.
    """

    found = {}
    for row in connection.exec_driver_sql(
        f"PRAGMA main.index_list({_quote(table)})"
    ).all():
        name, unique, partial = row[1], bool(row[2]), bool(row[4])
        columns = tuple(
            info[2]
            for info in connection.exec_driver_sql(
                f"PRAGMA main.index_info({_quote(name)})"
            ).all()
        )
        found[name] = (unique, partial, columns)
    return found


def drop_plan(connection) -> list[tuple[str, str, str]]:
    """(table, index, covering index) of each listed index to drop.

    Raises before any DDL when a listed index that exists is unique, partial,
    on other columns, or has no covering index that stays.
    """

    dropped = {name for _, name, _ in REDUNDANT_INDEXES}
    plan, problems = [], []
    cache: dict[str, dict] = {}
    for table, name, columns in REDUNDANT_INDEXES:
        if table not in cache:
            cache[table] = _indexes(connection, table)
        indexes = cache[table]
        if name not in indexes:
            continue
        unique, partial, actual = indexes[name]
        if unique or partial or actual != columns:
            problems.append(f"{table}.{name}: unique/partial or columns {actual}")
            continue
        covers = sorted(
            other
            for other, (_, other_partial, other_columns) in indexes.items()
            if other not in dropped
            and not other_partial
            and len(other_columns) >= len(columns)
            and other_columns[: len(columns)] == columns
        )
        if not covers:
            problems.append(f"{table}.{name}: no covering index stays")
            continue
        plan.append((table, name, covers[0]))
    if problems:
        raise RuntimeError(
            "cannot drop redundant indexes (0071): " + "; ".join(problems)
        )
    return plan


def drop_redundant_indexes(connection) -> list[tuple[str, str, str]]:
    """Drop the indexes of ``REDUNDANT_INDEXES`` (0071, #1442); SQLite only.

    Returns the (table, index, covering index) dropped.  Every check runs
    before the first ``DROP INDEX``, so a refused database keeps all of them.
    """

    if connection.dialect.name != "sqlite":
        return []
    plan = drop_plan(connection)
    for _, name, _ in plan:
        connection.exec_driver_sql(f"DROP INDEX IF EXISTS {_quote(name)}")
    return plan


def create_redundant_indexes(connection) -> None:
    """Create the ``REDUNDANT_INDEXES`` again, on the tables that exist."""

    tables = {
        row[0]
        for row in connection.exec_driver_sql(
            "SELECT name FROM main.sqlite_schema WHERE type='table'"
        ).all()
    }
    for table, name, columns in REDUNDANT_INDEXES:
        if table in tables:
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS {_quote(name)} ON {_quote(table)} "
                f"({', '.join(_quote(column) for column in columns)})"
            )


NEWS_LIST_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_news_list ON news_items ("
    "category, source_kind, status, time_consistency, "
    "impact_direction, symbols_json, canonical_key, "
    "dedupe_cluster_id, content_hash, display_time, "
    "time_basis, time_precision, published_at, event_at, "
    "event_date, event_id, collected_at)"
)
NEWS_LIST_COLUMNS = frozenset(NEWS_LIST_INDEX.partition("(")[2].rstrip(")").split(", "))


def _fallback_upgrade_on_connection(connection) -> None:
    from . import models  # noqa: F401
    from .db import Base

    if connection.dialect.name == "sqlite":
        preflight_instrument_identity(connection)
        preflight_settlement_identity(connection)
    # news_llm_results (0012) references news_items, and the 0006 repair below
    # refuses to rebuild a referenced news_items; create it after that repair.
    after_news_repair = [Base.metadata.tables["news_llm_results"]]
    Base.metadata.create_all(
        bind=connection,
        tables=[
            table
            for table in Base.metadata.sorted_tables
            if table not in after_news_repair
        ],
    )
    inspector = inspect(connection)
    # A pre-existing status is authoritative. Only rows from a schema that
    # lacked it receive the one-time legacy classification below.
    had_turnover_status = inspector.has_table(
        "market_bars"
    ) and "turnover_status" in _column_names(connection, "market_bars")
    for table_name, columns in _ADDITIVE_COLUMNS.items():
        if not inspector.has_table(table_name):
            continue
        existing = _column_names(connection, table_name)
        for column_name, definition in columns.items():
            if column_name not in existing:
                connection.execute(
                    text(
                        f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {definition}'
                    )
                )
    if inspector.has_table("market_bars") and not had_turnover_status:
        connection.execute(
            text(
                "UPDATE market_bars SET turnover_status = 'available' WHERE turnover > 0"
            )
        )
        connection.execute(
            text(
                "UPDATE market_bars SET turnover_reason = 'legacy_zero_ambiguous' "
                "WHERE turnover = 0"
            )
        )
        connection.execute(
            text(
                "UPDATE market_bars SET turnover_reason = 'legacy_invalid' "
                "WHERE turnover < 0 OR turnover IS NULL"
            )
        )
    _rebuild_instruments_if_needed(connection)
    _ensure_request_key_index(connection)
    _rebuild_signal_settlements_if_needed(connection)
    _rebuild_tracking_plans_if_needed(connection)
    ensure_portfolio_share_integer(connection)
    ensure_strategy_formula_version(connection)
    if inspect(connection).has_table("news_items"):
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_news_display_id" '
                'ON "news_items" ("display_time", "id")'
            )
        )
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_news_event_date" '
                'ON "news_items" ("event_date")'
            )
        )
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_news_time_consistency" '
                'ON "news_items" ("time_consistency")'
            )
        )
        ensure_news_json_server_defaults(connection)
    for table in after_news_repair:
        table.create(bind=connection, checkfirst=True)
    connection.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version VARCHAR(64) PRIMARY KEY, applied_at DATETIME NOT NULL)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0001_schema_v1', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0002_instrument_exchange_key', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0003_backtest_run_metadata', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0004_product_news_themes', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0005_news_temporal_contract', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0006_news_json_defaults', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0007_turnover_availability', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0008_portfolio_share_integer', CURRENT_TIMESTAMP)"
        )
    )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            f"VALUES ('{STRATEGY_FORMULA_REVISION}', CURRENT_TIMESTAMP)"
        )
    )
    # 0010 only adds technical_indicators, which create_all above already made.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0010_technical_indicators', CURRENT_TIMESTAMP)"
        )
    )
    # 0011 only adds schedule_runs/schedule_run_steps, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            f"VALUES ('{SCHEDULE_RUNS_REVISION}', CURRENT_TIMESTAMP)"
        )
    )
    # 0012 only adds news_llm_results, created above after the news repair.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0012_news_llm', CURRENT_TIMESTAMP)"
        )
    )
    # 0013 only adds candidate_runs/daily_candidates, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0013_candidates', CURRENT_TIMESTAMP)"
        )
    )
    # 0014 added theme_suggestions/theme_suggestion_news, which 0031 drops;
    # this path no longer creates them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0014_theme_suggestions', CURRENT_TIMESTAMP)"
        )
    )
    # 0015 only adds candidate_llm_notes, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0015_candidate_llm_notes', CURRENT_TIMESTAMP)"
        )
    )
    # 0016 only adds group_daily_score_archive, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0016_group_score_archive', CURRENT_TIMESTAMP)"
        )
    )
    # 0017 only adds tracking_plans/tracking_plan_sessions, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0017_tracking_plans', CURRENT_TIMESTAMP)"
        )
    )
    # 0018 only adds market_summaries, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0018_market_summaries', CURRENT_TIMESTAMP)"
        )
    )
    # 0019 only adds strategy_levels, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0019_strategy_levels', CURRENT_TIMESTAMP)"
        )
    )
    # 0020 only adds trading_calendar_days, also made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0020_trading_calendar', CURRENT_TIMESTAMP)"
        )
    )
    # 0021 only adds the chip_snapshots group columns, added above.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0021_chip_source_groups', CURRENT_TIMESTAMP)"
        )
    )
    # 0022 adds margin_lists (made by create_all) and an index on the
    # existing signals table, which create_all does not add; a partial legacy
    # schema without either column gets no index (as in the Alembic step).
    signal_columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("signals")')
    }
    if {"instrument_id", "signal_date"} <= signal_columns:
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_signals_instrument_date" '
                'ON "signals" ("instrument_id", "signal_date")'
            )
        )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0022_margin_lists', CURRENT_TIMESTAMP)"
        )
    )
    # 0023 adds signal_settlements.tracking_rules after the settlement
    # identity rebuild above (whose legacy shapes do not know it); stored rows
    # were computed with tracking_v1.
    if inspect(connection).has_table("signal_settlements"):
        settlement_columns = {
            row[1]
            for row in connection.exec_driver_sql(
                'PRAGMA table_info("signal_settlements")'
            )
        }
        if "tracking_rules" not in settlement_columns:
            connection.execute(
                text(
                    'ALTER TABLE "signal_settlements" ADD COLUMN "tracking_rules" '
                    "VARCHAR(20) NOT NULL DEFAULT 'tracking_v1'"
                )
            )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0023_settlement_tracking_rules', CURRENT_TIMESTAMP)"
        )
    )
    # 0024 adds two ingestion_runs indexes (#462). create_all makes them for a
    # new table but not for an existing one; a partial legacy schema without
    # the columns gets none (as in the Alembic step).
    run_columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("ingestion_runs")')
    }
    if {"run_type", "source", "status", "updated_at"} <= run_columns:
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_ingestion_runs_latest" '
                'ON "ingestion_runs" ("run_type", "source", "status", "updated_at")'
            )
        )
        connection.execute(
            text(
                'CREATE INDEX IF NOT EXISTS "ix_ingestion_runs_updated_at" '
                'ON "ingestion_runs" ("updated_at")'
            )
        )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0024_ingestion_run_indexes', CURRENT_TIMESTAMP)"
        )
    )
    # 0025 only adds no_trade_days (#454), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0025_no_trade_days', CURRENT_TIMESTAMP)"
        )
    )
    # 0026 (#476): create_all makes news_projection_state and
    # action_tier_snapshots; events gains updated_at, filled from collected_at.
    if inspect(connection).has_table("events"):
        event_columns = {
            row[1] for row in connection.exec_driver_sql('PRAGMA table_info("events")')
        }
        if "updated_at" not in event_columns:
            connection.execute(
                text('ALTER TABLE "events" ADD COLUMN "updated_at" DATETIME')
            )
        # A legacy partial events table may lack collected_at (as in 0026).
        if "collected_at" in event_columns:
            connection.execute(
                text(
                    "UPDATE events SET updated_at = collected_at "
                    "WHERE updated_at IS NULL"
                )
            )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0026_projection_snapshots', CURRENT_TIMESTAMP)"
        )
    )
    # 0027 only adds emerging_issuers (#512), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0027_emerging_issuers', CURRENT_TIMESTAMP)"
        )
    )
    # 0028 only adds monthly_revenues (#530), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0028_monthly_revenues', CURRENT_TIMESTAMP)"
        )
    )
    # 0029 (#552): nullable open/high/low/volume and the index/futures columns
    # of market_bars; an older table is rebuilt once with every row copied.
    if connection.dialect.name == "sqlite":
        upgrade_market_bars(connection)
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0029_market_bar_ohlc_nullable', CURRENT_TIMESTAMP)"
        )
    )
    # 0030 only adds trading_halts (#582), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0030_trading_halts', CURRENT_TIMESTAMP)"
        )
    )
    # 0031 (#629) drops the theme suggestion tables of an older database; their
    # rows were an aggregate of news_llm_results.  The child table goes first.
    # Like the Alembic revision, this runs once: not again after the marker is written.
    dropped = connection.execute(
        text(
            "SELECT 1 FROM schema_migrations "
            "WHERE version = '0031_drop_theme_suggestions'"
        )
    ).first()
    if dropped is None:
        for table in ("theme_suggestion_news", "theme_suggestions"):
            connection.execute(text(f"DROP TABLE IF EXISTS {table}"))
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0031_drop_theme_suggestions', CURRENT_TIMESTAMP)"
        )
    )
    # 0032 only adds preopen_news_checks (#755), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0032_preopen_news_checks', CURRENT_TIMESTAMP)"
        )
    )
    # 0033 only adds mainstream_runs / mainstream_items (#768), made by
    # create_all with their indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0033_mainstream_lists', CURRENT_TIMESTAMP)"
        )
    )
    # 0034 added h2_runs / h2_items (#881); 0035 below moves an older database's
    # rows out of them, and create_all no longer makes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0034_h2_lists', CURRENT_TIMESTAMP)"
        )
    )
    # 0035 (#1014): create_all made strategy_list_runs / strategy_list_items; an
    # older database's h2_runs / h2_items rows move into them as strategy h2 and
    # the two tables are dropped (a database without them has nothing to move).
    from .strategy_lists import move_h2_in

    move_h2_in(connection)
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0035_strategy_lists', CURRENT_TIMESTAMP)"
        )
    )
    # 0036 only adds theme_heat_runs / theme_heat_scores (#1017), made by
    # create_all with their indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0036_theme_heat', CURRENT_TIMESTAMP)"
        )
    )
    # 0037 only adds theme_cluster_runs / theme_cluster_members (#1018), made
    # by create_all with their indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0037_theme_clusters', CURRENT_TIMESTAMP)"
        )
    )
    # 0038 only adds futures_night_bars (#1040), made by create_all with its
    # indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0038_futures_night_bars', CURRENT_TIMESTAMP)"
        )
    )
    # 0039 only adds candidate_pool_runs / candidate_pool_items (#1020), made
    # by create_all with their indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0039_candidate_pool', CURRENT_TIMESTAMP)"
        )
    )
    # 0040 only adds premarket_ai_readings / premarket_ai_stocks /
    # premarket_ai_scores (#1041), made by create_all with their indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0040_premarket_ai', CURRENT_TIMESTAMP)"
        )
    )
    # 0041 only adds valuation_daily / shares_outstanding_daily (#1075), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0041_valuation_shares', CURRENT_TIMESTAMP)"
        )
    )
    # 0042 only adds quarterly_statements (#1083), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0042_quarterly_statements', CURRENT_TIMESTAMP)"
        )
    )
    # 0051 only adds ai_list_readings / ai_list_picks (#1145), made by create_all
    # with their indexes (0043 to 0050 are the research database's queued ones).
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0051_ai_list', CURRENT_TIMESTAMP)"
        )
    )
    # 0053 only adds ai_list_scores (#1147), made by create_all with its indexes
    # (0052 is #1149's).
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0053_ai_list_scores', CURRENT_TIMESTAMP)"
        )
    )
    # 0043 only adds securities_lending_daily / day_trade_daily (#1089), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0043_sbl_day_trade', CURRENT_TIMESTAMP)"
        )
    )
    # 0044 only adds trading_attentions / trading_disposals (#1090), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0044_trading_notices', CURRENT_TIMESTAMP)"
        )
    )
    # 0045 only adds market_bars.trade_count (#1094), added above with the
    # other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0045_market_bar_trade_count', CURRENT_TIMESTAMP)"
        )
    )
    # 0046 only adds financial_report_filings (#1100), made by create_all with
    # its indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0046_report_filings', CURRENT_TIMESTAMP)"
        )
    )
    # 0047 only adds foreign_holdings_daily (#1121), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0047_foreign_holdings', CURRENT_TIMESTAMP)"
        )
    )
    # 0048 only adds insider_holdings_monthly / insider_pledges_monthly /
    # insider_transfer_declarations (#1133), made by create_all with their
    # indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0048_insider_filings', CURRENT_TIMESTAMP)"
        )
    )
    # 0049 only adds index_constituents_daily (#1134), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0049_index_constituents', CURRENT_TIMESTAMP)"
        )
    )
    # 0050 only adds seventeen quarterly_statements columns (#1140), added above
    # with the other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0050_quarterly_statement_debt', CURRENT_TIMESTAMP)"
        )
    )
    # 0052 only adds index_constituent_changes (#1149), made by create_all with
    # its indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0052_index_constituent_changes', CURRENT_TIMESTAMP)"
        )
    )
    # 0054 makes tracking_plans.signal_id nullable and adds ai_list_pick_id
    # (rebuilt above), and adds ai_list_open_checks, made by create_all (#1148).
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0054_ai_list_plans', CURRENT_TIMESTAMP)"
        )
    )
    # 0055 only adds ai_list_readings.list_kind / ai_list_picks.list_kind
    # (#1230), added above with the other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0055_ai_list_kind', CURRENT_TIMESTAMP)"
        )
    )
    # 0056 only adds seven quarterly_statements columns (#1257), added above with
    # the other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0056_quarterly_statement_expenses', CURRENT_TIMESTAMP)"
        )
    )
    # 0057 only adds corporate_decisions (#1273), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0057_corporate_decisions', CURRENT_TIMESTAMP)"
        )
    )
    # 0058 only adds fund_holdings (#1312), made by create_all with its indexes.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0058_fund_holdings', CURRENT_TIMESTAMP)"
        )
    )
    # 0059 only adds capital_reduction_terms (#1322), made by create_all; only
    # the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0059_capital_reduction_terms', CURRENT_TIMESTAMP)"
        )
    )
    # 0060 only adds management_changes (#1324), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0060_management_changes', CURRENT_TIMESTAMP)"
        )
    )
    # 0061 only adds securities_lending_trades and securities_lending_fee_changes
    # (#1328), made by create_all with their indexes; only the research database
    # writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0061_securities_lending_trades', CURRENT_TIMESTAMP)"
        )
    )
    # 0062 only adds director_shortfall_monthly (#1330), made by create_all with
    # its indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0062_director_shortfall', CURRENT_TIMESTAMP)"
        )
    )
    # 0063 only adds stock_futures_daily, option_daily_summary and
    # taifex_contracts (#1333), made by create_all with their indexes; only the
    # research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0063_taifex_daily', CURRENT_TIMESTAMP)"
        )
    )
    # 0064 only adds large_trader_positions (#1336), made by create_all with
    # its indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0064_large_trader_positions', CURRENT_TIMESTAMP)"
        )
    )
    # 0065 only adds margin_ratio_adjustments (#1374), made by create_all with
    # its indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0065_margin_ratio_adjustments', CURRENT_TIMESTAMP)"
        )
    )
    # 0066 only adds four quarterly_statements columns (#1381), added above with
    # the other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0066_quarterly_statement_working_capital', CURRENT_TIMESTAMP)"
        )
    )
    # 0067 only adds fund_flows_monthly and fund_events (#1422), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0067_fund_flows', CURRENT_TIMESTAMP)"
        )
    )
    # 0068 only adds block_trades (#1436), made by create_all with its indexes;
    # only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0068_block_trades', CURRENT_TIMESTAMP)"
        )
    )
    # 0069 only adds warrants and warrant_underlying_daily (#1443), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0069_tpex_warrants', CURRENT_TIMESTAMP)"
        )
    )
    # 0070 only adds governance_evaluations (#1447), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0070_governance_evaluations', CURRENT_TIMESTAMP)"
        )
    )
    # 0071 drops the indexes another index of the table covers (#1442); the
    # rebuilds above may have made some of them again, so it runs last.
    drop_redundant_indexes(connection)
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0071_drop_redundant_indexes', CURRENT_TIMESTAMP)"
        )
    )
    # 0072 only adds io_flows and io_sectors (#1453), made by create_all with
    # their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0072_io_tables', CURRENT_TIMESTAMP)"
        )
    )
    # 0073 only adds three quarterly_statements columns (#1456), added above with
    # the other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0073_quarterly_statement_contract_liabilities', CURRENT_TIMESTAMP)"
        )
    )
    # 0074 only adds two quarterly_statements columns (#1463), added above with the
    # other additive columns.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0074_quarterly_statement_real_estate', CURRENT_TIMESTAMP)"
        )
    )
    # 0075 only adds xbrl_investees, xbrl_mainland_investees and xbrl_text_blocks
    # (#1466), made by create_all with their indexes; only the research database
    # writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0075_xbrl_notes', CURRENT_TIMESTAMP)"
        )
    )
    # 0076 only adds occupation_employment (#1487), made by create_all with its
    # index; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0076_occupation_employment', CURRENT_TIMESTAMP)"
        )
    )
    # 0077 only adds user_settings (#1508), made by create_all; it starts empty.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0077_user_settings', CURRENT_TIMESTAMP)"
        )
    )
    # 0078 only adds patent_grants (#1522), made by create_all with its indexes;
    # only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0078_patent_grants', CURRENT_TIMESTAMP)"
        )
    )
    # 0079 only adds commodity_prices (#1559), made by create_all with its index;
    # only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0079_commodity_prices', CURRENT_TIMESTAMP)"
        )
    )
    # 0080 only adds notify_sends (#1603), made by create_all with its indexes and
    # its append-only triggers (app.models.NOTIFY_SEND_GUARDS); it starts empty.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0080_notify_sends', CURRENT_TIMESTAMP)"
        )
    )
    # 0081 only adds perf_rollups (#1668), made by create_all with its unique key;
    # it starts empty.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0081_perf_rollups', CURRENT_TIMESTAMP)"
        )
    )
    # 0082 only adds workbench_flows (#1717), made by create_all with its unique key;
    # it starts empty.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0082_workbench_flows', CURRENT_TIMESTAMP)"
        )
    )
    # 0083 only adds trademark_registrations (#1748), made by create_all with its
    # indexes; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0083_trademark_registrations', CURRENT_TIMESTAMP)"
        )
    )
    # 0084 only adds us_patents, us_patent_assignees, us_patent_classes and
    # us_patent_citations (#1747), made by create_all with their indexes; only the
    # research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0084_us_patents', CURRENT_TIMESTAMP)"
        )
    )
    # 0085 only adds industry_macro_monthly and country_etf_daily (#1776), made by
    # create_all with their indexes; only the research database writes them.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0085_industry_macro', CURRENT_TIMESTAMP)"
        )
    )
    # 0086 only adds finmind_institutional_daily (#1755), made by create_all with its
    # index; only the research database writes it.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0086_finmind_institutional', CURRENT_TIMESTAMP)"
        )
    )
    # 0087 only adds us_adr_daily (#1792), made by create_all.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0087_us_adr_daily', CURRENT_TIMESTAMP)"
        )
    )
    # 0088 only adds group_rank_snapshots (#1848), made by create_all with its unique
    # key and its triggers (app.models.RANK_SNAPSHOT_GUARDS); it starts empty.
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0088_group_rank_snapshots', CURRENT_TIMESTAMP)"
        )
    )
    # 0089 adds a partial index to news_items (#1869). create_all makes it for a
    # new table but not for an existing one; a partial legacy schema without the
    # columns gets none (as in the Alembic step).
    news_columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("news_items")')
    }
    if {"event_id", "theme_ids_json"} <= news_columns:
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_news_feed_themes"
                " ON news_items (event_id, theme_ids_json)"
                " WHERE event_id IS NULL AND theme_ids_json != '[]'"
            )
        )
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0089_news_feed_themes_index', CURRENT_TIMESTAMP)"
        )
    )
    # 0090 adds the index with every column the news list reads (#1956), as 0089 does.
    if NEWS_LIST_COLUMNS <= news_columns:
        connection.execute(text(NEWS_LIST_INDEX))
    connection.execute(
        text(
            "INSERT OR REPLACE INTO schema_migrations(version, applied_at) "
            "VALUES ('0090_news_list_index', CURRENT_TIMESTAMP)"
        )
    )


def _fallback_upgrade(target_engine: Engine) -> None:
    """Upgrade with SQLAlchemy when Alembic is unavailable in the runtime.

    This path is intentionally additive so a desktop installation can open a
    legacy database without deleting or rewriting historical rows.  Normal
    deployments use the Alembic revision in ``backend/alembic/versions``.
    """

    if target_engine.dialect.name != "sqlite":
        with target_engine.begin() as connection:
            _fallback_upgrade_on_connection(connection)
        return

    # Parent-table rebuilds cannot run while SQLite foreign-key enforcement is
    # on.  A named savepoint keeps the complete compatibility upgrade atomic,
    # including SQLite DDL and schema_migrations marker writes.  The pragma is
    # toggled only outside the savepoint and restored to its original state.
    with target_engine.connect() as connection:
        connection.commit()
        original_foreign_keys = int(
            connection.exec_driver_sql("PRAGMA foreign_keys").scalar() or 0
        )
        connection.commit()
        savepoint = "fallback_upgrade"
        migration_error = None
        try:
            if original_foreign_keys:
                connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
                connection.commit()
            connection.exec_driver_sql(f'SAVEPOINT "{savepoint}"')
            try:
                preflight_instrument_identity(connection)
                preflight_settlement_identity(connection)
                check_sqlite_migration_integrity(connection)
                _fallback_upgrade_on_connection(connection)
                check_sqlite_migration_integrity(connection)
                if preflight_settlement_identity(connection) != "current":
                    raise RuntimeError(
                        "cannot migrate settlements: missing current identity after fallback"
                    )
                if preflight_instrument_identity(connection) != "current":
                    raise RuntimeError(
                        "cannot migrate instruments: missing current identity after fallback"
                    )
                connection.exec_driver_sql(f'RELEASE SAVEPOINT "{savepoint}"')
                connection.commit()
            except BaseException:
                try:
                    connection.exec_driver_sql(f'ROLLBACK TO SAVEPOINT "{savepoint}"')
                finally:
                    connection.exec_driver_sql(f'RELEASE SAVEPOINT "{savepoint}"')
                connection.rollback()
                raise
        except BaseException as error:
            migration_error = error
            raise
        finally:
            try:
                if connection.in_transaction():
                    connection.rollback()
                current_foreign_keys = int(
                    connection.exec_driver_sql("PRAGMA foreign_keys").scalar() or 0
                )
                if current_foreign_keys != original_foreign_keys:
                    connection.exec_driver_sql(
                        f"PRAGMA foreign_keys={'ON' if original_foreign_keys else 'OFF'}"
                    )
                    connection.commit()
                elif connection.in_transaction():
                    connection.commit()
            except BaseException as restore_error:
                if migration_error is not None:
                    raise migration_error from restore_error
                raise


def _escape_config_value(value: str) -> str:
    """Escape ``%`` so ConfigParser interpolation reads the value back verbatim.

    ``Config.set_main_option`` hands the value to ``ConfigParser.set``, which
    rejects a bare ``%`` and would expand a ``%(name)s`` token inside a path.
    """

    return value.replace("%", "%%")


def upgrade_database(target_engine: Engine) -> None:
    """Run the checked-in Alembic migration, with a local compatibility path."""

    try:
        from alembic import command
        from alembic.config import Config
    except ImportError:
        _fallback_upgrade(target_engine)
        return

    config_path = Path(ALEMBIC_CONFIG_PATH)
    if not config_path.exists():
        _fallback_upgrade(target_engine)
        return

    config = Config(str(config_path))
    config.set_main_option(
        "sqlalchemy.url",
        _escape_config_value(target_engine.url.render_as_string(hide_password=False)),
    )
    config.set_main_option(
        "script_location", _escape_config_value(str(config_path.parent / "alembic"))
    )
    # Reuse the configured engine so its SQLite foreign-key listener remains
    # active and tests can migrate an isolated database without touching the
    # production stock.db.
    config.attributes["connection"] = target_engine
    command.upgrade(config, "head")
