"""Every direct SQL read of a compressed JSON column goes through ``sl_json`` (#1615).

At stage 1 or 2 (app.json_storage) the eleven columns in ``COLUMNS`` may hold an
``SLJ`` blob instead of JSON text.  The ORM decodes them (app.packed_json), but SQL
that reads the column itself -- ``json_extract(metadata_json, ...)``, a raw
``SELECT data_json`` handed to ``json.loads``, or ``Model.column["key"]`` in
SQLAlchemy -- sees the blob and fails or returns nothing.  This scan covers the code
under backend/app, backend/worker, backend/alembic and tools/ (Python files and the
Python heredocs of shell scripts), the way test_raw_paths.py scans for direct reads
of a stored capture's file.

A column name that only compressed tables have (``metadata_json``, ``data_json``,
``rule_evidence_json``) counts in any SQL string.  A name that plain-JSON tables
share (``details_json``, ``features_json``, ``adjusted_ohlc_json``,
``conditions_json``) counts when the string names a compressed table that has it,
or names no table that has it (its table is a placeholder the scan cannot resolve).
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

from app import models
from app.json_storage import COLUMNS

ROOT = Path(__file__).resolve().parents[2]
ROOTS = ("backend/app", "backend/worker", "backend/alembic", "tools")

# A string is SQL when it has one of these; prose and identifiers do not.
SQL = re.compile(
    r"\b(?:select|where|update|insert|delete)\b|\bjson_\w+\s*\(|->>?", re.IGNORECASE
)
# Reading the column itself is fine inside sl_json(...), typeof(...) and IS [NOT] NULL.
ALLOWED_BEFORE = re.compile(r"(?:\bsl_json|\btypeof)\s*\(\s*$", re.IGNORECASE)
ALLOWED_AFTER = re.compile(r"^\s+is\s+(?:not\s+)?null\b", re.IGNORECASE)
# Expressions on an ORM column that compile to SQL reading the stored value.
ORM_METHODS = {
    "op",
    "as_string",
    "as_integer",
    "as_float",
    "as_boolean",
    "as_numeric",
    "as_json",
    "contains",
    "like",
    "ilike",
    "startswith",
    "endswith",
    "astext",
}
HEREDOC = re.compile(
    r"<<-?\s*'?(\w+)'?[^\n]*\n(.*?)^\s*\1\s*$", re.MULTILINE | re.DOTALL
)
PLACEHOLDER = "{?}"


def _owners() -> dict[str, set[str]]:
    """Each compressed column name -> every table that has a column of that name."""

    owners: dict[str, set[str]] = defaultdict(set)
    names = {key for key, _ in COLUMNS.values()}
    for table in models.Base.metadata.tables.values():
        for column in table.columns:
            if column.name in names:
                owners[column.name].add(table.name)
    return owners


OWNERS = _owners()
COMPRESSED = {(table, key) for table, (key, _) in COLUMNS.items()}
CLASSES = {
    mapper.class_.__name__: mapper.local_table.name
    for mapper in models.Base.registry.mappers
    if mapper.local_table is not None and mapper.local_table.name in COLUMNS
}
# "details_json.reread" is a path in prose: SQL never follows a column with ".name".
MENTION = re.compile(
    r"(?<![\w.])(?:\w+\.)?(" + "|".join(sorted(map(re.escape, OWNERS))) + r")\b(?!\.\w)"
)


def _constants(tree: ast.Module) -> dict[str, str]:
    """Module-level ``NAME = "text"`` assignments, to resolve f-string table names."""

    found = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value.value
    return found


def _text(node: ast.AST, constants: dict[str, str]) -> str | None:
    """The string NODE builds, with what cannot be resolved as a placeholder."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(value.value)
            elif isinstance(value.value, ast.Name) and value.value.id in constants:
                parts.append(constants[value.value.id])
            else:
                parts.append(PLACEHOLDER)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left, constants), _text(node.right, constants)
        if left is None and right is None:
            return None
        return (left or PLACEHOLDER) + (right or PLACEHOLDER)
    return None


def _strings(tree: ast.Module) -> list[tuple[int, str]]:
    """Every whole string expression of TREE except docstrings: "a" + f"b" is one."""

    constants = _constants(tree)
    skip: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (
            isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            )
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
        ):
            skip.add(id(body[0].value))
    found = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        text = _text(node, constants)
        if text is None:
            continue
        found.append((node.lineno, text))
        # The parts of a string already taken whole are not taken again.
        skip.update(id(child) for child in ast.walk(node) if child is not node)
    return found


def _counts(column: str, sql: str) -> bool:
    """Whether a mention of COLUMN in SQL reads a compressed column."""

    owners = OWNERS[column]
    if all((table, column) in COMPRESSED for table in owners):
        return True
    named = {table for table in owners if re.search(rf"\b{table}\b", sql)}
    return not named or any((table, column) in COMPRESSED for table in named)


def unwrapped_sql(sql: str) -> list[str]:
    """Mentions of a compressed column in SQL that read it without sl_json."""

    if not SQL.search(sql):
        return []
    found = []
    for match in MENTION.finditer(sql):
        if ALLOWED_BEFORE.search(sql[: match.start()]):
            continue
        if ALLOWED_AFTER.match(sql[match.end() :]):
            continue
        if _counts(match.group(1), sql):
            found.append(match.group(0))
    return found


def _orm_reads(tree: ast.Module) -> list[int]:
    """Lines where ``Model.column`` of a compressed column is read in SQL by the ORM."""

    parents = {
        id(child): node
        for node in ast.walk(tree)
        for child in ast.iter_child_nodes(node)
    }
    found = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in CLASSES
            and (CLASSES[node.value.id], node.attr) in COMPRESSED
        ):
            continue
        parent = parents.get(id(node))
        if isinstance(parent, ast.Subscript) and parent.value is node:
            found.append(node.lineno)
        elif isinstance(parent, ast.Attribute) and parent.attr in ORM_METHODS:
            found.append(node.lineno)
        elif isinstance(parent, ast.Call) and node in parent.args:
            function = parent.func
            name = (
                function.attr
                if isinstance(function, ast.Attribute)
                else getattr(function, "id", "")
            )
            through_func = isinstance(function, ast.Attribute) and (
                isinstance(function.value, ast.Name) and function.value.id == "func"
            )
            if (through_func and name != "sl_json") or name in {"cast", "type_coerce"}:
                found.append(node.lineno)
    return found


def direct_reads(source: str) -> list[tuple[int, str]]:
    """Lines of Python SOURCE reading a compressed column without sl_json."""

    tree = ast.parse(source)
    found = [
        (line, f"{', '.join(mentions)} in {text.strip()[:120]!r}")
        for line, text in _strings(tree)
        if (mentions := unwrapped_sql(text))
    ]
    found += [(line, "ORM expression on the stored value") for line in _orm_reads(tree)]
    return sorted(found)


def shell_reads(source: str) -> list[tuple[int, str]]:
    """direct_reads of each ``<<'PY'`` heredoc of a shell script, by script line."""

    found = []
    for match in HEREDOC.finditer(source):
        try:
            ast.parse(match.group(2))
        except SyntaxError:
            continue
        offset = source.count("\n", 0, match.start(2))
        found += [(line + offset, what) for line, what in direct_reads(match.group(2))]
    return found


def _files() -> list[Path]:
    return sorted(
        path
        for root in ROOTS
        for pattern in ("*.py", "*.sh")
        for path in (ROOT / root).rglob(pattern)
    )


def test_no_code_reads_a_compressed_column_without_sl_json():
    found = []
    for path in _files():
        source = path.read_text(encoding="utf-8")
        reads = shell_reads(source) if path.suffix == ".sh" else direct_reads(source)
        found += [
            f"{path.relative_to(ROOT).as_posix()}:{n}: {what}" for n, what in reads
        ]
    assert found == [], "\n".join(found)


def test_the_scan_knows_every_compressed_column_and_model():
    assert set(CLASSES.values()) == set(COLUMNS)
    for table, (key, _) in COLUMNS.items():
        assert table in OWNERS[key]


def test_the_scan_catches_a_direct_read():
    for sql in (
        "select json_extract(metadata_json, '$.calls') from ingestion_runs",
        "SELECT metadata_json FROM ingestion_runs WHERE id=?",
        "select r.metadata_json ->> '$.batches' from ingestion_runs r",
        "select json_extract(s.rule_evidence_json, '$.actionable') from signals s",
        "select details_json from group_daily_scores where trading_date=?",
        "select json_each.value from events, json_each(events.details_json)",
        "select data_json from {?} where source=?",
        "select details_json from {?} where trading_date=?",
        "select length(data_json) from fundamental_snapshots",
    ):
        assert unwrapped_sql(sql), sql
    for source in (
        "con.execute(f\"select json_extract(data_json, '$.x') from {TABLE}\")",
        'TABLE = "events"\ncon.execute(f"select details_json from {TABLE}")',
        'q = ("select h.id, h.metadata_json, "\n     + f"from ingestion_runs where id=?")',
        "select(func.json_extract(Signal.rule_evidence_json, '$.actionable'))",
        "select(GroupDailyScore.details_json['board'].as_string())",
        "where(IngestionRun.metadata_json.op('->')('$.x') == 1)",
        "select(type_coerce(Event.details_json, Text))",
    ):
        assert direct_reads(source), source
    assert shell_reads(
        "python - <<'PY'\nimport sqlite3\n"
        'db.execute("SELECT metadata_json FROM ingestion_runs WHERE id=?")\nPY\n'
    ) == [(3, "metadata_json in 'SELECT metadata_json FROM ingestion_runs WHERE id=?'")]


def test_the_scan_leaves_wrapped_reads_and_plain_tables_alone():
    for sql in (
        "select json_extract(sl_json(metadata_json), '$.calls') from ingestion_runs",
        "select sl_json(s.rule_evidence_json) from signals s",
        "select typeof(data_json) from monthly_revenues",
        "select id from ingestion_runs where metadata_json is not null",
        "select details_json from corporate_actions where action_date=?",
        "select h.details_json from trading_halts h",
        "select features_json from candidate_pool_items",
        "ingestion_runs.metadata_json holds the batches",
        "events where source is MOPS; details_json.reread not read",
        "metadata_json",
    ):
        assert not unwrapped_sql(sql), sql
    for source in (
        '"""select metadata_json from ingestion_runs"""',
        'TABLE = "trading_halts"\ncon.execute(f"select details_json from {TABLE}")',
        "select(func.sl_json(Signal.rule_evidence_json))",
        "select(IngestionRun.metadata_json).where(IngestionRun.id == 1)",
        "run.metadata_json['first_seen_at']",
        "f\"select total({json_length_sql('details_json')}) from group_daily_scores\"",
        "where(IngestionRun.metadata_json.is_(None))",
    ):
        assert not direct_reads(source), source
