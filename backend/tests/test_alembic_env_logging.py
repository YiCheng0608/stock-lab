"""A migration leaves the logging of the process it runs in alone (#1946).

backend/alembic/env.py configures logging from alembic.ini with ``fileConfig``, which by
default disables every logger that exists and always replaces the root handlers. Five times
(#771, #777, #1232, #1794, #1945) a warning was lost after a migration in the same process.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine

from app.migrations import upgrade_database

BACKEND = Path(__file__).resolve().parents[1]
RULE = (
    "backend/alembic/env.py {}: a migration must not change the caller's logging "
    "(#1946; fileConfig needs disable_existing_loggers=False and runs only when the "
    "root logger has no handler)"
)
# A worker command: no root handler, and its loggers exist before it migrates.
COMMAND = """
import logging, sys
from sqlalchemy import create_engine
from app.migrations import upgrade_database

logger = logging.getLogger("stock_lab.migration_logging_probe")
upgrade_database(create_engine("sqlite:///" + sys.argv[1]))
print("disabled" if logger.disabled else "enabled")
logger.warning("probe after the migration")
"""


def test_a_command_still_logs_after_it_migrates(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", "-c", COMMAND, str(tmp_path / "command.db")],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "enabled", RULE.format("disabled a logger")
    assert result.stderr.count("probe after the migration") == 1, result.stderr
    # alembic's own progress still reaches the console.
    assert "INFO  [alembic.runtime.migration] Running upgrade" in result.stderr


def test_the_callers_root_handlers_survive_a_migration(tmp_path, caplog):
    logger = logging.getLogger("stock_lab.migration_logging_probe")
    root = logging.getLogger()
    before = list(root.handlers)
    assert caplog.handler in before
    engine = create_engine(f"sqlite:///{(tmp_path / 'caller.db').as_posix()}")
    try:
        upgrade_database(engine)
    finally:
        engine.dispose()
        after = list(root.handlers)
        root.handlers[:] = before
    assert not logger.disabled, RULE.format("disabled a logger")
    assert after == before, RULE.format("replaced the root handlers")
    logger.warning("probe after the migration")
    assert "probe after the migration" in caplog.text
