"""industry_members_later (#1874): the months after #779's table, in a file of
their own, on test_industry_members_tool's fake exchanges."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_industry_members_tool.py"
_spec = importlib.util.spec_from_file_location("_industry_members_later_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_industry_members_later_base"] = base
_spec.loader.exec_module(base)
im = base.tool
_path = base.ROOT / "tools" / "research" / "industry_members_later.py"
_spec = importlib.util.spec_from_file_location("industry_members_later", _path)
tool = importlib.util.module_from_spec(_spec)
sys.modules["industry_members_later"] = tool
_spec.loader.exec_module(tool)

# mainstream_research and the rounds registered on #779's table hash it.
TABLE_DEFINITIONS_SHA256 = (
    "5f27891c0d41a8cf9939d9c3dde8474447c96cbf200acfdb17dfb13d040b1f7b"
)
PERIODS = tuple(("2014-12", "2015-01", *rest) for _a, _b, *rest in base.PERIODS)


@pytest.fixture
def small(monkeypatch):
    """The fake exchanges' two months; #779's own periods stay the real ones."""

    monkeypatch.setattr(im, "CATEGORY_NAMES", base.NAMES)
    monkeypatch.setattr(im, "PACE", {})
    monkeypatch.setattr(tool, "PERIODS", PERIODS)


def run_fetch(out, source):
    return tool.fetch(
        out, "2014-12", "2015-01",
        get=source, now=base._daytime, sleep=lambda seconds: None,
    )  # fmt: skip


def test_the_table_of_779_and_its_definitions_are_unchanged():
    assert im.CODE_PERIODS is base.CONFIRMED_PERIODS
    assert max(period[1] for period in im.CODE_PERIODS) == "2024-09"
    assert im.definitions_sha256() == TABLE_DEFINITIONS_SHA256
    assert (tool.TABLE_NAME, tool.MANIFEST_NAME) != (im.TABLE_NAME, im.MANIFEST_NAME)


def test_the_periods_cover_the_missing_months_once():
    for exchange in im.EXCHANGES:
        for month in im.months("2024-10", "2026-10"):
            codes = tool.codes_of(month, exchange)
            assert codes and set(codes) <= set(im.GROUP_LABELS[exchange])
        for month in ("2024-09", "2026-11"):
            with pytest.raises(ValueError):
                tool.codes_of(month, exchange)


def test_fetch_and_build_write_the_later_files_only(small, tmp_path):
    before = (im.CODE_PERIODS, im.definitions_sha256())
    source = base.FakeSource(base.answers())
    summary = run_fetch(tmp_path, source)
    assert summary["stopped"] is None and summary["failed"] == 0
    result = tool.build(tmp_path, first="2014-12", last="2015-01")
    assert (im.CODE_PERIODS, im.definitions_sha256()) == before
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {
        tool.TABLE_NAME, tool.MANIFEST_NAME, im.REQUESTS_NAME,
    }  # fmt: skip
    content = (tmp_path / tool.TABLE_NAME).read_bytes()
    table = json.loads(content)
    assert table["fields"] == list(im.ROW_FIELDS)
    assert table["definitions_sha256"] == im.definitions_sha256()
    january = im.members_on(table["rows"], base.JAN)
    assert {r[6] for r in january} == {"1101", "2475", "3008", "3105", "8183", "3093"}
    sent = len(source.urls)
    run_fetch(tmp_path, source)
    assert len(source.urls) == sent  # stored answers are not asked again
    assert tool.build(tmp_path, first="2014-12", last="2015-01") == result
    assert (tmp_path / tool.TABLE_NAME).read_bytes() == content


def test_the_periods_are_put_back_when_the_build_fails(small, tmp_path):
    before = im.CODE_PERIODS
    with pytest.raises(im.BuildError, match="is not in the raw"):
        tool.build(tmp_path, first="2014-12", last="2015-01")
    assert im.CODE_PERIODS is before
    assert not (tmp_path / tool.TABLE_NAME).exists()


def test_the_research_db_is_read_on_a_read_only_mount(small, tmp_path):
    """No -shm next to it: the module's own ``mode=ro`` cannot open it (#1881)."""

    out, folder = tmp_path / "out", tmp_path / "volume"
    out.mkdir()
    folder.mkdir()
    db = folder / "stock.db"
    con = sqlite3.connect(db)
    con.execute("pragma journal_mode=wal")
    con.execute(
        "create table raw_payloads (id, endpoint, data_as_of, payload_path, sha256)"
    )
    con.close()  # the last connection takes the -wal and -shm along
    run_fetch(out, base.FakeSource(base.answers()))
    folder.chmod(0o555)
    try:
        with pytest.raises(sqlite3.OperationalError):
            im.completeness([["2014-12-31", im.TWSE, *[""] * 7]], db)
        result = tool.build(out, db, first="2014-12", last="2015-01")
    finally:
        folder.chmod(0o755)
    assert result["no_stored_answer"] == 4  # two days, two exchanges
    assert im.sqlite3 is sqlite3


def test_the_first_refusal_stops_the_fetch(small, tmp_path):
    url = im.url_for(im.TPEX, date(2014, 12, 31), "26")
    source = base.FakeSource(base.answers(), status=429, failing=url)
    summary = run_fetch(tmp_path, source)
    assert "TPEx: blocked" in summary["stopped"]
    assert [u for u in source.urls if "tpex" in u] == [url]


def test_the_command_reports_a_failed_build(tmp_path, capsys):
    assert tool.main(["build", "--out", str(tmp_path)]) == im.FAILED_EXIT
    assert "build failed" in capsys.readouterr().err
