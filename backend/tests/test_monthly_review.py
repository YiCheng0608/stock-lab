"""tools/research/monthly_review.py: the month's review in one command (#1062).

The entries run as their own commands (``subprocess_runner``); here they run
in this process (``in_process``, each tool's own ``main``) so the daily window
can be held off, on forward_watch's synthetic copy (``test_forward_watch.build``,
sessions from 2025-10-01 past the frozen starts).  The lists are fed made-up
``review.json`` parts: their rules are docs/spec/evidence.md 每月檢討.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_forward_watch as fwt  # noqa: E402

mr = fwt._tool("monthly_review")
# the module monthly_review holds: another test file may load forward_watch
# again after test_forward_watch did (its own ``_tool``), so not fwt.tool
fw = mr.fw
lib = mr.lib
pr = mr.pr
fe = mr.fe

MONTH = "2026-12"
CUTOFF = date(2026, 12, 31)
APP_PATHS = fwt.APP_PATHS


def in_process(tool: str, argv: list[str]) -> tuple[int, str, str]:
    """The entry's own ``main`` here, with the environment put back after it
    (research_report.load_actions points app.config at the copy)."""

    saved = {key: os.environ.get(key) for key in APP_PATHS}
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = lib._load(tool).main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return code, out.getvalue(), err.getvalue()


def review_argv(db: Path, out: Path, *extra: str) -> list[str]:
    return [
        "--db",
        str(db),
        "--month",
        MONTH,
        "--out",
        str(out),
        "--min-free-gb",
        "0",
        *extra,
    ]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


POOL_DAY = date(2026, 12, 1)


def add_pool(path: Path) -> None:
    """One evening pool on 2026-12-01 (four stocks, one left out by the cap), so
    the pool entry has numbers to compare alone and under the review; a
    candidate_pool_v2 run with its theme_rising source (#1222)."""

    from datetime import datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import CandidatePoolItem, CandidatePoolRun

    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        run = CandidatePoolRun(
            trading_date=POOL_DAY,
            version="candidate_pool_v2",
            phase="evening",
            status="computed",
            cap=40,
            config_json={"liquidity_days": 20, "min_average_lots": 1.0},
            computed_at=datetime(2026, 12, 1, 13, 40),
        )
        db.add(run)
        db.flush()
        for rank, (instrument_id, sources, selected) in enumerate(
            [
                (1, ["rule_signal", "news"], True),
                (2, ["volume"], True),
                (3, ["theme_rising", "volume"], True),
                (4, ["chips"], False),
            ],
            start=1,
        ):
            db.add(
                CandidatePoolItem(
                    run_id=run.id,
                    trading_date=POOL_DAY,
                    version="candidate_pool_v2",
                    phase="evening",
                    instrument_id=instrument_id,
                    rank=rank if selected else None,
                    tier=2
                    if "rule_signal" in sources
                    else 3
                    if "theme_rising" in sources
                    else 5,
                    selected=selected,
                    reject_reason=None if selected else "cap",
                    source_count=len(sources),
                    sources_json=[
                        {"source": name, "value": {}, "data_date": "2026-12-01"}
                        for name in sources
                    ],
                )
            )
        db.commit()
    engine.dispose()


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    path = fwt.build(tmp_path_factory.mktemp("review") / "stock.db")
    add_pool(path)
    return path


@pytest.fixture(scope="module")
def review_run(copy_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("run") / "out"
    patch = pytest.MonkeyPatch()
    fwt.no_window(patch)
    try:
        code = mr.main(review_argv(copy_db, out), runner=in_process)
    finally:
        patch.undo()
    return code, out


# --- one command, every entry --------------------------------------------------


def test_the_cutoff_is_the_months_last_session(copy_db):
    assert mr.month_cutoff(copy_db, MONTH) == CUTOFF
    assert mr.month_cutoff(copy_db, "2026-11") == date(2026, 11, 30)
    assert mr.month_cutoff(copy_db, "2020-01") is None


def test_every_entry_runs_in_order(copy_db, tmp_path):
    names = [step["name"] for step in mr.steps(copy_db, tmp_path, CUTOFF, 0)]
    assert names == [
        "H1",
        *fw.active(),
        "candidate_scorecard",
        "feature_evidence",
        "candidate_pool_score",
        "premarket_errors",
        "premarket_score_report",
        "ai_list_score_report",
        "group_hit_rate",
    ]


def test_the_review_runs_every_entry(review_run):
    code, out = review_run
    review = read_json(out / "review.json")
    assert review["failed"] == [], review["steps"]
    assert code == 0
    assert set(review["steps"]) == {
        "H1",
        *fw.active(),
        "candidate_scorecard",
        "feature_evidence",
        "candidate_pool_score",
        "premarket_errors",
        "premarket_score_report",
        "ai_list_score_report",
        "group_hit_rate",
    }
    for name in (
        "H1",
        *fw.active(),
        "candidate_scorecard",
        "feature_evidence",
        "candidate_pool_score",
    ):
        assert (out / name / "tables.json").is_file(), name
        assert (out / name / "summary.md").is_file(), name
    assert (out / "premarket_errors" / "cases.json").is_file()
    assert (out / "premarket_errors" / "cases.md").is_file()
    assert (out / "premarket_score_report" / "report.md").is_file()
    assert (out / "ai_list_score_report" / "report.md").is_file()
    assert review["cutoff"] == CUTOFF.isoformat()
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith(f"# 每月檢討 {MONTH}")
    assert summary.index("## 變差") < summary.index("## 變強") < summary.index("## H1")


# what changes from one run to the next, whoever runs it
VOLATILE = ("command", "tool_commit", "elapsed_seconds", "peak_memory_gb")


def normalized(path: Path) -> dict:
    tables = read_json(path)
    for key in VOLATILE:
        tables.pop(key, None)
    if "copy" in tables:
        tables["copy"].pop("mtime", None)
    return tables


@pytest.mark.parametrize(
    "name",
    [
        "H1",
        *fw.active(),
        "candidate_scorecard",
        "feature_evidence",
        "candidate_pool_score",
        "premarket_errors",
    ],
)
def test_each_entrys_output_is_the_one_it_writes_alone(
    review_run, copy_db, tmp_path, monkeypatch, name
):
    _code, out = review_run
    step = next(s for s in mr.steps(copy_db, tmp_path, CUTOFF, 0) if s["name"] == name)
    fwt.no_window(monkeypatch)
    code, _stdout, stderr = in_process(step["tool"], step["argv"])
    assert code == 0, stderr
    tables = step.get("tables", "tables.json")
    assert normalized(tmp_path / name / tables) == normalized(out / name / tables)


def test_the_pool_entry_has_the_fixture_pool(review_run):
    _code, out = review_run
    review = read_json(out / "review.json")
    pool = review["pool"]
    assert pool["range"] == [POOL_DAY.isoformat(), POOL_DAY.isoformat()]
    assert pool["comparisons"] == 56
    assert pool["sources"]["volume"]["5"]["days"] == 1
    assert pool["sources"]["theme_rising"]["5"]["days"] == 1
    assert pool["sources"]["volume"]["5"]["verdict"] == "樣本不足"
    assert review["errors"]["proposal_gate"]["status"] == "insufficient_sample"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert summary.index("## 候選池的對答案") < summary.index("## 早盤 AI 判錯清單")
    assert summary.index("## 早盤 AI 判錯清單") < summary.index("## 早盤 AI 判讀月報")
    assert summary.index("## 早盤 AI 判讀月報") < summary.index("## AI 名單對答案月報")
    assert "樣本不足，不提案" in summary
    assert "| `theme_rising` | 1 |" in summary
    assert f"第 {mr.VERSION} 版改了什麼：{mr.VERSION_NOTES[mr.VERSION]}" in summary


def add_short_pool(path: Path) -> None:
    """A short_pool_v1 evening on the pool day (#1229): newer than the
    candidate pool's run, naming other stocks with other sources."""

    from datetime import datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import CandidatePoolItem, CandidatePoolRun

    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        run = CandidatePoolRun(
            trading_date=POOL_DAY,
            version="short_pool_v1",
            phase="evening",
            status="computed",
            cap=60,
            config_json={"liquidity_days": 20, "min_average_lots": 5000.0},
            computed_at=datetime(2026, 12, 1, 14, 0),
        )
        db.add(run)
        db.flush()
        for rank, instrument_id in enumerate((1, 2, 3, 4, 5), start=1):
            db.add(
                CandidatePoolItem(
                    run_id=run.id,
                    trading_date=POOL_DAY,
                    version="short_pool_v1",
                    phase="evening",
                    instrument_id=instrument_id,
                    rank=rank,
                    tier=5,
                    selected=True,
                    source_count=1,
                    sources_json=[
                        {"source": "breakout20", "value": {}, "data_date": "2026-12-01"}
                    ],
                )
            )
        db.commit()
    engine.dispose()


def test_a_short_pool_run_leaves_the_pool_entry_unchanged(
    review_run, copy_db, tmp_path, monkeypatch
):
    """#1229 AC-2: the review's pool entry is candidate_pool_score's tables,
    which read the candidate pool only."""

    import shutil

    _code, out = review_run
    copied = tmp_path / "stock.db"
    shutil.copyfile(copy_db, copied)
    add_short_pool(copied)
    work = tmp_path / "work"
    step = next(
        s for s in mr.steps(copied, work, CUTOFF, 0) if s["name"] == mr.POOL_SCORE
    )
    fwt.no_window(monkeypatch)
    code, _stdout, stderr = in_process(step["tool"], step["argv"])
    assert code == 0, stderr
    ok = {mr.POOL_SCORE: {"status": mr.OK}}
    assert mr.pool_facts(work, ok) == mr.pool_facts(out, ok)
    tables = "tables.json"
    without = normalized(out / mr.POOL_SCORE / tables)
    with_short = normalized(work / mr.POOL_SCORE / tables)
    without.pop("copy", None)
    with_short.pop("copy", None)
    assert with_short == without


def test_a_previous_of_the_first_version_is_read(
    review_run, copy_db, tmp_path, monkeypatch
):
    """12/02's review.json is format 1 of monthly_review 1, without the pool
    and the AI's misses: January's review reads it as it is."""

    _code, out = review_run
    first = read_json(out / "review.json")
    for key in ("pool", "errors"):
        first.pop(key)
    first.update(version=1, month="2026-11")
    (tmp_path / "last").mkdir()
    (tmp_path / "last" / "review.json").write_text(json.dumps(first), encoding="utf-8")
    fwt.no_window(monkeypatch)
    argv = review_argv(copy_db, tmp_path / "out", "--previous", str(tmp_path / "last"))
    assert mr.main(argv, runner=in_process) == 0
    review = read_json(tmp_path / "out" / "review.json")
    assert review["previous"]["month"] == "2026-11"
    assert review["feature_comparison"] is None


def test_the_premarket_report_is_the_clis_on_the_copy(review_run, copy_db, monkeypatch):
    _code, out = review_run
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from worker import pipeline, premarket_score_report

    engine = create_engine(f"sqlite:///{copy_db}")
    monkeypatch.setattr(pipeline, "SessionLocal", sessionmaker(bind=engine))
    try:
        alone = premarket_score_report.run(MONTH)
    finally:
        engine.dispose()
    assert (out / "premarket_score_report" / "report.md").read_text(
        encoding="utf-8"
    ) == alone + "\n"


def test_the_ai_list_report_is_the_clis_on_the_copy(review_run, copy_db, monkeypatch):
    _code, out = review_run
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from worker import ai_list_score_report, pipeline

    engine = create_engine(f"sqlite:///{copy_db}")
    monkeypatch.setattr(pipeline, "SessionLocal", sessionmaker(bind=engine))
    try:
        alone = ai_list_score_report.run(MONTH)
    finally:
        engine.dispose()
    assert (out / "ai_list_score_report" / "report.md").read_text(
        encoding="utf-8"
    ) == alone + "\n"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "- 原始輸出：`ai_list_score_report/report.md`" in summary
    # #1233: both list kinds and their overlap, one heading level down.
    section = summary[summary.index("## AI 名單對答案月報\n") :]
    for heading in ("### 短線", "### 持有", "### 兩份重疊"):
        assert f"\n{heading}\n" in section


def test_the_rule_list_is_the_baseline_only():
    """#1142 4/4 第 21 列: the rule list is recorded, not proposed (VERSION 3)."""

    assert mr.SCORECARD_NOTE == "規則名單是對答案的基準：只記錄，不提案"
    assert "#1147" in mr.VERSION_NOTES[3]


def test_a_review_of_version_3_is_still_a_previous(copy_db, tmp_path):
    """#1833, #1955, #1995: versions 4 to 6 keep the layout and the lists' rules."""

    assert mr.VERSION == 6 and mr.REVIEW_FORMAT == 1

    def runner(tool, argv):
        return 1, json.dumps({"refused": ["off"]}), ""

    def lists(folder, previous=None):
        review = mr.run_review(
            copy_db, MONTH, tmp_path / folder, CUTOFF, previous=previous,
            previous_dir=tmp_path / "last" if previous else None, runner=runner,
            premarket=lambda db, month: "", ai_list=lambda db, month: "",
        )  # fmt: skip
        return review["lists"]

    lists("last")
    old = read_json(tmp_path / "last" / "review.json")
    old.update(version=3, month="2026-11")
    del old["steps"]["group_hit_rate"]
    old["failed"].remove("group_hit_rate")
    (tmp_path / "last" / "review.json").write_text(json.dumps(old), encoding="utf-8")
    previous, problem = mr.read_previous(tmp_path / "last")
    assert problem is None and previous["version"] == 3
    found = lists("now", previous)
    assert found["worse"] == old["lists"]["worse"]
    assert found["better"] == old["lists"]["better"]
    # the new entry failed here too, and is in neither list
    assert "group_hit_rate" not in json.dumps(found, ensure_ascii=False)


def test_a_version_3_previous_gives_the_same_filled_lists(tmp_path):
    """The two lists with something in them, against a stored version 3."""

    def stored(version):
        folder = tmp_path / str(version)
        folder.mkdir()
        old = made_review(
            features=verdicts(
                features={"short_change_5": {"5": "weak"}},
                conditions={"margin_ok": {"5": "evidence"}},
            )
        )
        old.update(format=mr.REVIEW_FORMAT, version=version, month="2026-11")
        (folder / "review.json").write_text(json.dumps(old), encoding="utf-8")
        previous, problem = mr.read_previous(folder)
        assert problem is None
        return previous

    current = made_review(
        features=verdicts(
            features={"short_change_5": {"5": "evidence"}},
            conditions={"margin_ok": {"5": "reversed"}},
        )
    )
    used = {"margin_ok": ["a live strategy"]}
    old, new = stored(3), stored(mr.VERSION)
    worse, better = mr.worse(current, old), mr.better(current, old, used)
    assert names(worse) == ["margin_ok:T+5"]
    assert names(better) == ["short_change_5:T+5"]
    assert worse == mr.worse(current, new)
    assert better == mr.better(current, new, used)


def test_a_failing_group_hit_rate_is_its_section_only(copy_db, tmp_path, monkeypatch):
    fwt.no_window(monkeypatch)

    def runner(tool, argv):
        if tool == "group_hit_rate":
            raise RuntimeError("hit rate crash")
        if tool == "candidate_scorecard":
            return in_process(tool, argv)
        return 1, json.dumps({"refused": ["off"]}), ""

    review = mr.run_review(copy_db, MONTH, tmp_path / "out", CUTOFF, runner=runner)
    assert review["steps"]["group_hit_rate"]["status"] == "failed"
    for name in ("candidate_scorecard", "premarket_score_report"):
        assert review["steps"][name]["status"] == "ok"
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    section = summary[summary.index("## 熱門族群命中率與漏選") :]
    assert "hit rate crash" in section


def test_the_group_hit_rate_section_is_its_brief(review_run):
    _code, out = review_run
    brief = read_json(out / "group_hit_rate" / "tables.json")["brief"]
    summary = (out / "summary.md").read_text(encoding="utf-8")
    section = summary[summary.index("## 熱門族群命中率與漏選") :]
    assert "\n".join(brief) in section
    assert brief[0].startswith("**不能下結論")


def test_a_row_added_to_watches_runs(copy_db, tmp_path, monkeypatch):
    monkeypatch.setitem(fw.WATCHES, "X4-later", dict(fw.WATCHES["X4"]))
    ran = []

    def runner(tool, argv):
        ran.append((tool, argv[argv.index("--out") + 1]))
        return 1, json.dumps({"refused": ["test"]}), ""

    mr.run_review(
        copy_db,
        MONTH,
        tmp_path / "out",
        CUTOFF,
        runner=runner,
        premarket=lambda db, month: "",
    )
    assert ("forward_watch", str(tmp_path / "out" / "X4-later")) in ran


def test_one_failing_entry_leaves_the_others_running(copy_db, tmp_path, monkeypatch):
    fwt.no_window(monkeypatch)

    def runner(tool, argv):
        if "--watch" in argv and argv[argv.index("--watch") + 1] == "H2":
            return 2, json.dumps({"refused": ["H2 broke"]}), ""
        if tool == "feature_evidence":
            raise RuntimeError("feature crash")
        return in_process(tool, argv)

    out = tmp_path / "out"
    code = mr.main(review_argv(copy_db, out), runner=runner)
    assert code == 1
    review = read_json(out / "review.json")
    assert review["failed"] == ["H2", "feature_evidence"]
    assert review["steps"]["H2"]["reason"] == "拒絕：H2 broke"
    assert (
        "RuntimeError: feature crash" in review["steps"]["feature_evidence"]["reason"]
    )
    for name in review["steps"]:
        if name not in review["failed"]:
            assert review["steps"][name]["status"] == "ok", name
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "- **失敗**：拒絕：H2 broke" in summary


def test_a_failing_premarket_report_is_its_section_only(copy_db, tmp_path):
    def runner(tool, argv):
        return 1, json.dumps({"refused": ["off"]}), ""

    def broken(db, month):
        raise ValueError("no table")

    review = mr.run_review(
        copy_db, MONTH, tmp_path / "out", CUTOFF, runner=runner, premarket=broken
    )
    assert review["steps"]["premarket_score_report"]["reason"] == "ValueError: no table"
    assert review["steps"]["ai_list_score_report"]["status"] == "ok"


def test_a_failing_ai_list_report_is_its_section_only(copy_db, tmp_path):
    def runner(tool, argv):
        return 1, json.dumps({"refused": ["off"]}), ""

    def broken(db, month):
        raise ValueError("no such table: ai_list_scores")

    review = mr.run_review(
        copy_db, MONTH, tmp_path / "out", CUTOFF, runner=runner, ai_list=broken
    )
    reason = review["steps"]["ai_list_score_report"]["reason"]
    assert reason.startswith("副本沒有 `ai_list_scores` 表")
    assert review["steps"]["premarket_score_report"]["status"] == "ok"
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert summary.index("## AI 名單對答案月報") < summary.index(reason)


# --- refused before any entry runs -----------------------------------------------


def never(tool, argv):
    raise AssertionError("no entry runs when the review is refused")


def test_the_review_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    fwt.no_window(monkeypatch)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    out = tmp_path / "out"
    assert mr.main(review_argv(copy_db, out), runner=never) == 2
    assert "refused" in capsys.readouterr().out
    assert not out.exists()


def test_the_review_refuses_the_daily_window(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(
        research, "daily_window_problem", lambda now: "Taipei time 22:00 is inside"
    )
    out = tmp_path / "out"
    assert mr.main(review_argv(copy_db, out), runner=never) == 2
    assert "22:00" in capsys.readouterr().out
    assert not out.exists()


def test_the_review_refuses_too_little_memory(copy_db, tmp_path, monkeypatch, capsys):
    fwt.no_window(monkeypatch)
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "free_memory_gb", lambda *args: 0.5)
    out = tmp_path / "out"
    argv = review_argv(copy_db, out)
    argv[argv.index("--min-free-gb") + 1] = "2"
    assert mr.main(argv, runner=never) == 2
    assert "--min-free-gb 2" in capsys.readouterr().out
    assert not out.exists()


def test_the_review_refuses_a_month_the_copy_lacks(
    copy_db, tmp_path, monkeypatch, capsys
):
    fwt.no_window(monkeypatch)
    out = tmp_path / "out"
    argv = review_argv(copy_db, out)
    argv[argv.index("--month") + 1] = "2020-01"
    assert mr.main(argv, runner=never) == 2
    assert "2020-01" in capsys.readouterr().out


def test_the_review_refuses_a_previous_without_review_json(
    copy_db, tmp_path, monkeypatch, capsys
):
    fwt.no_window(monkeypatch)
    (tmp_path / "last").mkdir()
    argv = review_argv(copy_db, tmp_path / "out", "--previous", str(tmp_path / "last"))
    assert mr.main(argv, runner=never) == 2
    assert "review.json" in capsys.readouterr().out


def test_the_review_refuses_a_previous_not_before_the_month(
    copy_db, tmp_path, monkeypatch, capsys
):
    fwt.no_window(monkeypatch)
    (tmp_path / "last").mkdir()
    (tmp_path / "last" / "review.json").write_text(
        json.dumps({"format": mr.REVIEW_FORMAT, "month": MONTH}), encoding="utf-8"
    )
    argv = review_argv(copy_db, tmp_path / "out", "--previous", str(tmp_path / "last"))
    assert mr.main(argv, runner=never) == 2
    assert f"--previous 的月份 {MONTH} 不在 {MONTH} 之前" in capsys.readouterr().out


def test_the_review_refuses_an_out_with_files(copy_db, tmp_path, monkeypatch, capsys):
    fwt.no_window(monkeypatch)
    out = tmp_path / "out"
    (out / "premarket_score_report").mkdir(parents=True)
    (out / "premarket_score_report" / "report.md").write_text("old", encoding="utf-8")
    assert mr.main(review_argv(copy_db, out), runner=never) == 2
    assert "不是空的" in capsys.readouterr().out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert mr.main(review_argv(copy_db, empty), runner=lambda *a: (1, "", "")) == 1


def test_the_review_refuses_a_previous_of_another_format(
    copy_db, tmp_path, monkeypatch, capsys
):
    fwt.no_window(monkeypatch)
    (tmp_path / "last").mkdir()
    (tmp_path / "last" / "review.json").write_text(
        json.dumps({"format": 0, "month": "2026-11"}), encoding="utf-8"
    )
    argv = review_argv(copy_db, tmp_path / "out", "--previous", str(tmp_path / "last"))
    assert mr.main(argv, runner=never) == 2
    assert "格式版本" in capsys.readouterr().out


# --- the lists (docs/spec/evidence.md 每月檢討) ---------------------------------


def forward_fact(code: str, kind: str, days: int, mean: float, t: float) -> dict:
    excess = {"days": days, "mean": mean, "t": t}
    return {
        "code": code,
        "kind": kind,
        "note": fw.KIND_NOTES.get(kind, "只當紀錄，不改 H1 成立與否"),
        # the verdict the entry itself writes (forward_judge, M = 60)
        "verdict": pr.forward_judge(excess, 60),
        "days": days,
        "min_days": 60,
        "excess": {"taiex": excess, "population": excess},
    }


def verdicts(features: dict | None = None, conditions: dict | None = None) -> dict:
    return {
        "version": fe.VERSION,
        "range": ["2024-09-30", "2026-11-30"],
        "verdicts": {
            "features": features or {},
            "conditions": conditions or {},
        },
    }


def made_review(**parts) -> dict:
    review = {
        "forward": {},
        "failed": [],
        "scorecard": {"range": [None, None], "candidates": 0, "horizons": {}},
        "features": verdicts(),
    }
    review.update(parts)
    return review


def names(items: list[dict], kind: str | None = None) -> list[str]:
    return [item["name"] for item in items if kind is None or item["kind"] == kind]


def pool_fact(verdicts: dict[str, dict[str, str]]) -> dict:
    return {
        "range": ["2026-12-01", "2026-12-31"],
        "comparisons": 54,
        "sources": {
            source: {
                horizon: {"days": 60, "mean": 0.001, "t": 2.5, "verdict": verdict}
                for horizon, verdict in by.items()
            }
            for source, by in verdicts.items()
        },
    }


def test_a_pool_source_losing_is_worse_and_passing_is_better():
    review = made_review(
        pool=pool_fact(
            {
                "volume": {"5": "輸給基準", "20": "沒有優勢"},
                "chips": {"5": "通過", "20": "通過"},
                "news": {"5": "樣本不足", "20": "方向一致但不顯著"},
            }
        )
    )
    worse = mr.worse(review, None)
    better = mr.better(review, None, {})
    assert names(worse, "pool") == ["pool:volume:T+5"]
    assert names(better, "pool") == ["pool:chips:T+5", "pool:chips:T+20"]
    assert worse[names(worse).index("pool:volume:T+5")]["action"] == mr.POOL_NOTE
    assert better[names(better).index("pool:chips:T+5")]["action"].startswith(
        "只當紀錄"
    )


def test_a_failed_pool_entry_is_in_both_lists():
    review = made_review(pool=None)
    for items in (mr.worse(review, None), mr.better(review, None, {})):
        assert "candidate_pool_score" in names(items, "failed")


def test_a_forward_object_losing_is_listed_from_60_sessions_only():
    review = made_review(
        forward={
            "X4": forward_fact("X4", fw.WATCH, 59, -0.01, -3.0),
            "H2-product": forward_fact("H2", fw.PRODUCT, 60, -0.01, -3.0),
            "H2": forward_fact("H2", fw.PASSED, 80, -0.01, -1.5),
        }
    )
    assert review["forward"]["X4"]["verdict"] == "樣本不足"
    items = mr.worse(review, None)
    assert names(items, "forward") == ["H2-product"]
    (item,) = [i for i in items if i["kind"] == "forward"]
    assert item["action"] == fw.KIND_NOTES[fw.PRODUCT]
    assert "輸給基準" in item["text"]


def test_h1_losing_is_a_record_only():
    fact = forward_fact("H1", "H1 前瞻", 250, -0.01, -2.5)
    fact["note"] = "只當紀錄，不改 H1 成立與否"
    items = mr.worse(made_review(forward={"H1": fact}), None)
    assert names(items, "forward") == ["H1"]
    assert items[0]["action"].startswith("只當紀錄")


def test_a_forward_object_passing_is_listed_stronger_as_a_record():
    review = made_review(
        forward={
            "F2": forward_fact("F2", fw.WATCH, 60, 0.01, 2.5),
            "P2": forward_fact("P2", fw.WATCH, 59, 0.01, 2.5),
        }
    )
    items = mr.better(review, None, {})
    assert names(items, "forward") == ["F2"]
    assert items[0]["action"] == "只當紀錄；" + fw.KIND_NOTES[fw.WATCH]
    assert names(mr.worse(review, None), "forward") == []


def test_the_scorecard_losing_is_listed_from_60_days():
    daily = {"days": 59, "mean": -0.01, "t": -3.0}
    assert mr.scorecard_verdict(daily) == "樣本不足"
    assert mr.scorecard_verdict({**daily, "days": 60}) == "輸給基準"
    assert mr.scorecard_verdict({"days": 0, "mean": None, "t": None}) == "樣本不足"
    card = {
        "range": ["2026-10-01", "2026-11-30"],
        "candidates": 100,
        "horizons": {
            "5": {"verdict": "輸給基準", "mean": -0.01, "t": -3.0, "days": 60},
            "20": {"verdict": "樣本不足", "mean": -0.01, "t": -3.0, "days": 40},
        },
    }
    items = mr.worse(made_review(scorecard=card), None)
    assert names(items, "scorecard") == ["candidate_scorecard:T+5"]
    assert items[0]["action"] == mr.SCORECARD_NOTE


def test_the_product_features_come_from_the_product_rows():
    assert mr.product_features() == {
        "high_gap_240": ["H2-product"],
        "revenue_yoy": ["X4-product"],
        "eps_growth_yield": ["X4-product"],
    }
    assert mr.product_unmatched() == {"X4-product": ["eps_yield_raw"]}


def test_the_rank_order():
    order = sorted(mr.RANKS, key=mr.RANKS.get, reverse=True)
    assert order == ["evidence", "weak", "not_selected", "reversed"]
    assert set(mr.RANKS) | {mr.UNRANKED} == set(fe.VERDICTS)


def test_a_downgrade_of_a_live_condition_or_a_product_feature_is_worse():
    previous = {
        "features": verdicts(
            features={
                "high_gap_240": {"5": "evidence", "20": "weak"},
                "momentum_20": {"5": "evidence", "20": "evidence"},
                "revenue_yoy": {"5": "cannot_tell", "20": "weak"},
            },
            conditions={
                "breakout_rule": {"5": "weak", "20": "weak"},
                "margin_ok": {"5": "weak", "20": "not_selected"},
            },
        )
    }
    current = verdicts(
        features={
            "high_gap_240": {"5": "weak", "20": "weak"},
            "momentum_20": {"5": "reversed", "20": "evidence"},
            "revenue_yoy": {"5": "not_selected", "20": "cannot_tell"},
        },
        conditions={
            "breakout_rule": {"5": "weak", "20": "reversed"},
            "margin_ok": {"5": "evidence", "20": "not_selected"},
        },
    )
    items = mr.worse(made_review(features=current), previous)
    # momentum_20 is no product feature: a downgrade there is not listed;
    # to or from 無法判定 is neither up nor down
    assert names(items) == ["breakout_rule:T+20", "high_gap_240:T+5"]
    assert "方向一致但不顯著 → 驗證段反轉" in items[0]["text"]
    assert "H2-product" in items[1]["text"]
    changes = mr.feature_changes(current, previous)
    unranked = [row for row in changes if row["direction"] == "不排序"]
    assert {(row["key"], row["horizon"]) for row in unranked} == {
        ("revenue_yoy", "5"),
        ("revenue_yoy", "20"),
    }


def test_an_upgraded_unused_feature_is_stronger():
    previous = {
        "features": verdicts(
            features={
                "short_change_5": {"5": "not_selected", "20": "weak"},
                "day_trade_ratio": {"5": "weak", "20": "reversed"},
                "trust_buy_days_5": {"5": "not_selected", "20": "not_selected"},
                "volume_ratio": {"5": "cannot_tell", "20": "not_selected"},
            }
        )
    }
    current = verdicts(
        features={
            "short_change_5": {"5": "weak", "20": "evidence"},
            # reversed → not_selected is up, but under 方向一致但不顯著
            "day_trade_ratio": {"5": "weak", "20": "not_selected"},
            # used by H1
            "trust_buy_days_5": {"5": "evidence", "20": "not_selected"},
            # from 無法判定: no rank
            "volume_ratio": {"5": "evidence", "20": "not_selected"},
        },
        # a condition is in the rules already: never stronger
        conditions={"margin_ok": {"5": "evidence"}},
    )
    used = {"trust_buy_days_5": ["portfolio_research:H1"]}
    items = mr.better(made_review(features=current), previous, used)
    # T+5 before T+20: the horizons by number, not as strings
    assert names(items) == ["short_change_5:T+5", "short_change_5:T+20"]
    assert "沒有證據 → 方向一致但不顯著" in items[0]["text"]


def test_the_used_features_are_read_from_the_registered_definitions(tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(
        json.dumps({"entries": [{"hypothesis": "X1", "round": 1}]}), encoding="utf-8"
    )
    used = mr.registered_features(ledger)
    assert "explore_research:X1" in used["momentum_120"]
    assert "portfolio_research:H1" in used["trust_buy_days_5"]
    assert "forward_watch:H2" in used["high_gap_240"]
    real = mr.registered_features()
    assert "explore_research:X2" in real["high_gap_240"]


def test_without_a_previous_month_no_feature_is_compared():
    current = verdicts(features={"short_change_5": {"5": "evidence"}})
    review = made_review(
        features=current, forward={"X4": forward_fact("X4", fw.WATCH, 60, -0.01, -3)}
    )
    worse, better = mr.worse(review, None), mr.better(review, None, {})
    assert names(worse) == ["X4", "feature_evidence"]
    assert names(better) == ["feature_evidence"]
    assert "沒有上個月可比（沒有 --previous），不列" in worse[-1]["text"]
    assert "沒有上個月可比" in better[-1]["text"]
    assert mr.feature_changes(current, None) == []


def test_a_key_last_month_lacked_is_said_not_compared():
    # a horizon (short_change_5 T+20), a feature and a condition added without
    # a new feature_evidence.VERSION
    previous = {
        "features": verdicts(
            features={"short_change_5": {"5": "weak"}},
            conditions={"margin_ok": {"5": "weak"}},
        )
    }
    current = verdicts(
        features={
            "short_change_5": {"5": "weak", "20": "evidence"},
            "high_gap_240": {"20": "reversed"},
        },
        conditions={"margin_ok": {"5": "weak"}, "breakout_rule": {"5": "reversed"}},
    )
    review = made_review(features=current)
    better = mr.better(review, previous, {})
    # in feature_evidence.FEATURES's order
    assert [(i["kind"], i["name"]) for i in better] == [
        ("note", "high_gap_240:T+20"),
        ("note", "short_change_5:T+20"),
    ]
    assert better[1]["text"] == "`short_change_5` T+20：上個月沒有，不比"
    # worse: the conditions, then the product strategies' features only
    worse = mr.worse(review, previous)
    assert [(i["kind"], i["name"]) for i in worse] == [
        ("note", "breakout_rule:T+5"),
        ("note", "high_gap_240:T+20"),
    ]
    changes = mr.feature_changes(current, previous)
    assert [(r["key"], r["horizon"], r["direction"]) for r in changes] == [
        ("breakout_rule", "5", "上個月沒有，不比"),
        ("short_change_5", "20", "上個月沒有，不比"),
        ("high_gap_240", "20", "上個月沒有，不比"),
    ]


def test_h1_states_the_judged_window_days():
    fact = forward_fact("H1", "H1 前瞻", 300, -0.01, -2.5)
    fact["excess"]["population"] = {"days": 250, "mean": -0.01, "t": -2.5}
    fact["verdict"] = "輸給基準"
    item = mr.worse(made_review(forward={"H1": fact}), None)[0]
    assert item["name"] == "H1"
    assert "判定窗口 250 日（至今 300 日）" in item["text"]


def test_a_failed_forward_entry_is_in_both_lists():
    review = made_review(failed=["H1", "X4"])
    assert names(mr.better(review, None, {}), "failed") == ["H1", "X4"]
    assert names(mr.worse(review, None), "failed") == ["H1", "X4"]


def test_another_feature_evidence_version_is_not_compared():
    previous = {"features": {**verdicts(), "version": fe.VERSION - 1}}
    items = mr.worse(made_review(), previous)
    assert names(items) == ["feature_evidence"]
    assert "判定規則改版" in items[0]["text"]
    previous = {"features": None}
    assert (
        "上個月 feature_evidence 失敗" in mr.worse(made_review(), previous)[0]["text"]
    )


def test_the_eps_denominator_version_is_not_compared_and_says_why():
    # #1636: version 3 → 4 changed eps_yield's and eps_growth_yield's denominator;
    # the month it changes compares nothing and names what changed.
    assert fe.VERSION == 4
    previous = {"features": {**verdicts(), "version": 3}}
    review = made_review()
    why = (
        "判定規則改版（第 3 版→第 4 版），不比。"
        "第 4 版（#1636）只改兩個特徵的分母：EPS 殖利率與 EPS 年增額 ÷ 股價改除以 T 當天的未還原收盤；"
        "之前除以還原收盤，還原係數含 T 之後的除權息與減資，等於偷看了未來。"
    )
    assert [i["text"] for i in mr.worse(review, previous)] == [f"特徵與條件降級：{why}"]
    assert [i["text"] for i in mr.better(review, previous, {})] == [f"特徵升級：{why}"]
    assert mr.feature_changes(review["features"], previous) == []
    # two versions apart: both changes are named
    older = {"features": {**verdicts(), "version": 2}}
    text = mr.worse(review, older)[0]["text"]
    assert "第 2 版→第 4 版" in text
    assert fe.VERSION_CHANGES[3] in text and fe.VERSION_CHANGES[4] in text
    assert fe.VERSION_CHANGES[2] not in text


def test_a_failed_entry_is_listed_as_not_judged():
    review = made_review(failed=["H2", "candidate_scorecard"], scorecard=None)
    items = mr.worse(review, None)
    assert names(items, "failed") == ["H2", "candidate_scorecard"]
    assert items[0]["text"] == "H2 失敗，未判"


def test_the_previous_review_feeds_the_next_month(
    review_run, copy_db, tmp_path, monkeypatch
):
    _code, last = review_run
    previous = read_json(last / "review.json")
    assert previous["format"] == mr.REVIEW_FORMAT
    fwt.no_window(monkeypatch)

    def runner(tool, argv):
        if tool == "feature_evidence":
            target = Path(argv[argv.index("--out") + 1])
            target.mkdir(parents=True)
            tables = read_json(last / "feature_evidence" / "tables.json")
            part = tables["horizons"]["20"]["conditions"]["breakout_rule"]
            part["verdict"] = (
                "reversed" if part["verdict"] != "reversed" else "evidence"
            )
            (target / "tables.json").write_text(json.dumps(tables), encoding="utf-8")
            return 0, "", ""
        return 1, json.dumps({"refused": ["skipped here"]}), ""

    previous["month"] = "2026-11"
    folder = tmp_path / "last"
    folder.mkdir()
    (folder / "review.json").write_text(json.dumps(previous), encoding="utf-8")
    out = tmp_path / "out"
    argv = review_argv(copy_db, out, "--previous", str(folder))
    assert mr.main(argv, runner=runner, premarket=lambda db, month: "") == 1
    review = read_json(out / "review.json")
    assert review["previous"]["month"] == "2026-11"
    assert [row["key"] for row in review["feature_changes"]] == ["breakout_rule"]
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "### 判定有變（和上個月比）" in summary


def test_a_copy_without_the_premarket_tables_says_so(copy_db, tmp_path):
    import sqlite3
    import shutil

    older = tmp_path / "older.db"
    shutil.copy(copy_db, older)
    con = sqlite3.connect(older)
    con.execute("drop table premarket_ai_readings")
    con.commit()
    con.close()
    status = mr.run_premarket(older, MONTH, tmp_path / "out", mr.premarket_text)
    assert status["status"] == "failed"
    assert status["reason"].startswith("副本沒有 `premarket_ai_readings` 表")


def test_an_entry_on_a_copy_without_its_table_says_so(copy_db, tmp_path):
    """Before 0039/0040 reach production the pool and the AI's misses have no
    table: their section says the migration is not deployed yet."""

    older = tmp_path / "older.db"
    older.write_bytes(copy_db.read_bytes())
    con = sqlite3.connect(older)
    con.execute("drop table candidate_pool_items")
    con.commit()
    con.close()
    step = next(
        s
        for s in mr.steps(older, tmp_path, CUTOFF, 0)
        if s["name"] == "candidate_pool_score"
    )

    def runner(tool, argv):
        return in_process_no_window(tool, argv)

    status = mr.run_tool_step(step, tmp_path / "out", runner, older)
    assert status["status"] == "failed"
    assert status["reason"].startswith("副本沒有 `candidate_pool_items` 表（alembic")


def in_process_no_window(tool: str, argv: list[str]) -> tuple[int, str, str]:
    patch = pytest.MonkeyPatch()
    fwt.no_window(patch)
    try:
        code, out, err = in_process(tool, argv)
    except Exception as exc:  # noqa: BLE001 - the subprocess would print it
        code, out, err = 1, "", f"{type(exc).__name__}: {exc}"
    finally:
        patch.undo()
    return code, out, err


def test_the_combination_runs_as_a_watches_key(review_run):
    """#1316: C1 is a ``WATCHES`` key, so the review runs it; its section names
    its first session instead of a list of its own."""

    _code, out = review_run
    review = read_json(out / "review.json")
    fact = review["forward"]["C1"]
    assert (fact["code"], fact["kind"], fact["verdict"]) == (
        "C1",
        "前瞻觀察（組合）",
        "樣本不足",
    )
    assert fact["first_session"] == "2026-12-07"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    section = summary[summary.index("\n## C1\n") :]
    section = section[: section.index("\n## ", 1)]
    assert "- C1 前瞻觀察（組合）的前瞻紀錄" in section
    assert "- 組合的第一個交易日：2026-12-07" in section
    assert "第一個有名單的訊號日" not in section


@pytest.mark.parametrize("name", ["REV", "REVF"])
def test_the_nominations_run_as_watches_keys(review_run, name):
    """#2007, #2031: REV and REVF start after the month, so the review runs
    them, says they have no list yet and ends well."""

    _code, out = review_run
    fact = read_json(out / "review.json")["forward"][name]
    assert (fact["code"], fact["kind"], fact["days"], fact["verdict"]) == (
        name,
        "前瞻觀察（初篩提名）",
        0,
        "樣本不足",
    )
    summary = (out / "summary.md").read_text(encoding="utf-8")
    section = summary[summary.index(f"\n## {name}\n") :]
    section = section[: section.index("\n## ", 1)]
    assert f"- {name} 前瞻觀察（初篩提名）的前瞻紀錄" in section
    assert "沒有跑過驗證段，不是通過" in section
    assert "- 第一個有名單的訊號日：沒有名單" in section


# --- 三區預覽 (#1712) --------------------------------------------------------------


def test_the_swing_zone_is_the_section_of_the_zones(review_run):
    """#1712: TZW is an active ``WATCHES`` key, so the review runs it and
    writes its section for #699, 樣本不足 before 60 days; the ended TZS
    (#1955) and TZT (#1995) are neither run nor listed."""

    _code, out = review_run
    review = read_json(out / "review.json")
    fact = review["forward"]["TZW"]
    assert (fact["kind"], fact["verdict"]) == ("研究預覽", "樣本不足")
    summary = (out / "summary.md").read_text(encoding="utf-8")
    section = summary[summary.index("\n## 三區預覽（研究預覽，未經驗證）\n") :]
    section = section[: section.index("\n## ", 1)]
    head, swing, raw = [x for x in section.splitlines() if x.startswith("- ")]
    assert head == (
        "- 三區預覽（研究預覽，未經驗證）：`three_zone_preview` 第 1 版去重後的波段區，"
        f"基準是同池全部；{fw.KIND_NOTES[fw.PREVIEW]}"
    )
    assert swing.startswith("- 波段（`TZW`")
    assert 0 < fact["days"] < 60  # the fixture's sessions from 2026-12-21
    assert swing.endswith(f"樣本不足（累積 {fact['days']}／60 日）")
    assert raw.startswith("- 原始輸出：`TZW/`（")
    assert "| 區 | 1 探索與驗證" not in section  # the table from 60 days only
    assert "重疊" not in section


def test_an_ended_object_is_neither_run_nor_listed(review_run):
    _code, out = review_run
    text = (out / "review.json").read_text(encoding="utf-8")
    review = json.loads(text)
    summary = (out / "summary.md").read_text(encoding="utf-8")
    for key in ("TZS", "TZT"):
        assert key not in review["steps"] and key not in review["forward"]
        assert key not in text and not (out / key).exists()
        assert key not in summary
        # its definition was registered all the same: its features stay used ones
        assert key in fw.WATCHES and key not in fw.active()
    assert "CC3" in review["forward"] and "\n## CC3\n" in summary


def test_a_failed_ended_object_is_in_neither_list():
    review = made_review(failed=["TZS", "TZT", "TZW"])
    assert names(mr.better(review, None, {}), "failed") == ["TZW"]
    assert names(mr.worse(review, None), "failed") == ["TZW"]


def test_any_row_with_an_end_leaves_the_review(copy_db, tmp_path, monkeypatch):
    """The row's field decides, not the key; a product's features with it."""

    ended = {"ended": CUTOFF, "ended_by": "https://example.invalid/decision"}
    monkeypatch.setitem(fw.WATCHES, "H2-product", fw.WATCHES["H2-product"] | ended)
    listed = [step["name"] for step in mr.steps(copy_db, tmp_path, CUTOFF, 0)]
    assert "H2-product" not in listed and "H2" in listed
    assert "H2-product" not in str(mr.product_features())


def zone_tables(key: str, days: int, statuses: list[str]) -> dict:
    zone = {"TZS": "短線", "TZT": "趨勢", "TZW": "波段"}[key]
    excess = {"days": days, "mean": 0.0001, "t": 1.0}
    overlap = {"adjacent": True, "mean": 0.4, "days": days, "skipped_days": 0}
    return {
        "days": days,
        "min_days": 60,
        "excess": {"taiex": excess, "population": excess},
        "curves": {key: {"max_drawdown": -0.1}, "population": {"max_drawdown": -0.12}},
        "zone": {
            "name": zone,
            "hold": 5,
            "counts": {"empty_days": 2, "under_top_days": 9},
            "net_expectancy": {"trades": 30, "mean": 0.004},
            "overlaps": {
                "short_trend": overlap,
                "trend_swing": overlap,
                "short_swing": {**overlap, "adjacent": False},
            },
        },
        "decision": {
            "points": {str(n): {"status": s} for n, s in enumerate(statuses, 1)}
        },
    }


def write_zone(out: Path, key: str, tables: dict) -> None:
    (out / key).mkdir(parents=True)
    (out / key / "tables.json").write_text(json.dumps(tables), encoding="utf-8")


def test_the_swing_zones_decision_table_comes_at_60_days(tmp_path):
    """The swing zone alone at ``min_days`` (#1995), whatever is left of the
    two ended zones."""

    status = {"TZW": {"status": mr.OK}}
    points = ["不成立", "成立", "成立", "不成立"]
    write_zone(tmp_path, "TZW", zone_tables("TZW", 60, points))
    lines = mr.zone_lines(status, tmp_path)
    assert "| 區 | 1 探索與驗證 | 2 回撤 | 3 重疊 | 4 向前紀錄 |" in lines
    rows = [line for line in lines if line.startswith("| 波段")]
    assert rows == [
        "| 波段（`TZW`） | 不成立 | 成立 | "
        "成立（趨勢區已併入，這一點只當紀錄） | 不成立 |"
    ]
    (zone,) = [line for line in lines if line.startswith("- 波段（`TZW`")]
    assert zone.endswith("；滿 60 日")
    text = "\n".join(lines)
    for gone in ("TZS", "TZT", "樣本不足", "提案", "一區", "兩區"):
        assert gone not in text, gone


def test_the_swing_zone_short_of_60_days_has_no_decision_table(tmp_path):
    write_zone(tmp_path, "TZW", zone_tables("TZW", 59, ["不成立"] * 4))
    lines = mr.zone_lines({"TZW": {"status": mr.OK}}, tmp_path)
    assert not any(line.startswith("| 區 |") for line in lines)
    assert any(line.endswith("樣本不足（累積 59／60 日）") for line in lines)


def test_a_failed_zone_says_so_in_the_zones_section(tmp_path):
    lines = mr.zone_lines({"TZW": {"status": mr.FAILED}}, tmp_path)
    assert "- TZW：**失敗**，見上面 `TZW` 那段" in lines
    assert not any(line.startswith("| 區 |") for line in lines)
