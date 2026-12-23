"""Raw captures kept as ``<sha256>.json.gz`` (#1439): what collect writes, and
tools/ops/raw_compress.py, which converts the plain files written before."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import RawPayload
from app.raw_paths import compress, compressed_file, read_raw_bytes
from test_daily_schedule import DAY, combined, database, no_network  # noqa: F401
from test_daily_schedule import CodedFetcher
from worker import pipeline, sources

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ops"))
sys.path.insert(0, str(ROOT / "tools" / "audit"))
sys.path.insert(0, str(ROOT / "tools" / "research"))

import raw_compress  # noqa: E402
import raw_files  # noqa: E402
from test_daily_gate import no_real_log  # noqa: E402, F401

TAIPEI = timezone(timedelta(hours=8))
# 15:30 Taipei: outside the daily job and away from an even hour.
QUIET = datetime(2026, 12, 10, 15, 30, tzinfo=TAIPEI)


def _quiet() -> datetime:
    return QUIET


# --- AC-2: collect writes compressed captures ------------------------------------


def test_a_collect_stores_its_captures_compressed_and_the_audit_reads_them_whole(
    database,  # noqa: F811
    tmp_path,
):
    result = pipeline.collect(DAY, adapter=combined(CodedFetcher()))
    assert result["status"] == "success", result
    raw_dir = Path(sources.RAW_DIR)
    with database() as db:
        rows = db.scalars(select(RawPayload)).all()
    assert rows
    for row in rows:
        path = Path(row.payload_path)
        assert path.name == f"{row.sha256}.json"  # the path recorded is unchanged
        assert not path.exists()
        assert compressed_file(path).is_file()
        assert hashlib.sha256(read_raw_bytes(row.payload_path)).hexdigest() == (
            row.sha256
        )
        meta = path.with_name(f"{row.sha256}.meta.json")
        assert json.loads(meta.read_text("utf-8"))["sha256"] == row.sha256
    files = sorted(p.name for p in raw_dir.rglob("*") if p.is_file())
    assert all(name.endswith((".json.gz", ".meta.json")) for name in files), files
    # tools/audit/raw_files.py hashes the decompressed bytes.
    report = raw_files.scan(tmp_path / "schedule.db", None, quick=False)
    assert report["raw_payloads"] == len(rows)
    assert report["damaged"] == 0, report


def test_a_zip_and_its_meta_keep_their_paths():
    data = b"PK\x03\x04 an archive (#1439)"
    digest = hashlib.sha256(data).hexdigest()
    target = Path(sources.RAW_DIR, "mops_tifrs", "2026", "12", "10", f"{digest}.zip")
    assert sources.ensure_raw_file(target, data, {"sha256": digest}) == (
        sources.RAW_MISSING
    )
    assert target.read_bytes() == data
    assert not compressed_file(target).exists()
    assert sorted(p.name for p in target.parent.iterdir()) == [
        f"{digest}.meta.json",
        f"{digest}.zip",
    ]


def test_a_whole_plain_capture_already_there_is_kept():
    """A capture stored before #1439 is not rewritten when the same content comes again."""

    content = sources._encode_payload({"a": 1})
    digest = hashlib.sha256(content).hexdigest()
    target = Path(sources.RAW_DIR, "twse", "2026", "12", "10", f"{digest}.json")
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    assert sources.ensure_raw_file(target, content, {"sha256": digest}) is None
    assert target.read_bytes() == content
    assert not compressed_file(target).exists()


@pytest.mark.parametrize("damage", [b"", b"x" * 7], ids=["empty", "other"])
def test_a_damaged_plain_capture_is_replaced_by_a_compressed_one(damage):
    content = sources._encode_payload({"a": 1})
    digest = hashlib.sha256(content).hexdigest()
    target = Path(sources.RAW_DIR, "twse", "2026", "12", "10", f"{digest}.json")
    target.parent.mkdir(parents=True)
    target.write_bytes(damage)
    assert sources.ensure_raw_file(target, content, {"sha256": digest}) is not None
    assert not target.exists()
    assert read_raw_bytes(str(target)) == content


def test_a_damaged_gz_is_rewritten():
    content = sources._encode_payload({"a": 1})
    digest = hashlib.sha256(content).hexdigest()
    target = Path(sources.RAW_DIR, "twse", "2026", "12", "10", f"{digest}.json")
    target.parent.mkdir(parents=True)
    compressed_file(target).write_bytes(b"\x1f\x8b broken")
    assert sources.raw_file_state(target, digest) == sources.RAW_DAMAGED
    assert sources.ensure_raw_file(target, content, {"sha256": digest}) == (
        sources.RAW_DAMAGED
    )
    assert sources.raw_file_state(target, digest, len(content)) is None
    assert read_raw_bytes(str(target)) == content


def test_restoring_a_cited_file_reads_todays_compressed_capture():
    """pipeline._restore_cited_raw_file copies the refetched capture, now a .gz, back
    to the file an older row cites (#772)."""

    today = sources.capture_payload(
        "twse",
        "https://example.test/x",
        {"a": 1},
        "2026-12-10",
        collected_at=datetime(2026, 12, 10, 1),
    )
    cited = Path(sources.RAW_DIR, "twse", "2026", "12", "01", today.payload_path.name)
    row = RawPayload(
        id=1,
        source="twse",
        endpoint="https://example.test/x",
        payload_path=str(cited),
        sha256=today.sha256,
        data_as_of="2026-12-01",
        collected_at=datetime(2026, 12, 1, 1),
    )
    assert compressed_file(today.payload_path).is_file()
    pipeline._restore_cited_raw_file(row, today)
    assert compressed_file(cited).is_file()
    assert read_raw_bytes(str(cited)) == read_raw_bytes(str(today.payload_path))


# --- AC-3: the conversion tool ---------------------------------------------------


def _write(raw: Path, relative: str, content: bytes) -> Path:
    path = raw / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _fixture_raw(raw: Path) -> dict[str, Path]:
    """Captures of two sources, their metadata, a zip, a damaged and an empty file."""

    files = {}
    for index, source in enumerate(["twse", "twse", "tpex", "mops"]):
        content = json.dumps({"n": index, "rows": [[index, "台積電"]] * 40}).encode()
        sha = _sha(content)
        files[f"capture{index}"] = _write(
            raw, f"{source}/2026/12/0{index + 1}/{sha}.json", content
        )
        _write(raw, f"{source}/2026/12/0{index + 1}/{sha}.meta.json", b'{"m": 1}')
    zipped = b"PK\x03\x04 zip"
    files["zip"] = _write(raw, f"mops_tifrs/2026/12/01/{_sha(zipped)}.zip", zipped)
    other = _sha(b"what the name says")
    files["damaged"] = _write(raw, f"twse/2026/12/05/{other}.json", b"other bytes")
    files["empty"] = _write(raw, f"tpex/2026/12/05/{_sha(b'gone')}.json", b"")
    files["not_a_capture"] = _write(raw, "twse/notes.json", b"{}")
    return files


def _snapshot(raw: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(raw).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(raw.rglob("*"))
        if path.is_file()
    }


def _contents(raw: Path) -> dict[str, bytes]:
    return {name: data for name, (data, _mtime) in _snapshot(raw).items()}


def test_the_conversion_compresses_checks_and_leaves_other_files(tmp_path):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    before = _contents(raw)
    result = raw_compress.convert(raw, now=_quiet)
    assert (result["scanned"], result["converted"], result["resumed"]) == (6, 4, 0)
    assert result["mismatched"] == 2 and result["errors"] == 0
    assert result["bytes_saved"] > 0 and result["stopped"] is None
    for index in range(4):
        path = files[f"capture{index}"]
        assert not path.exists()
        packed = compressed_file(path)
        assert packed.read_bytes() == compress(before[path.relative_to(raw).as_posix()])
        assert _sha(read_raw_bytes(str(path))) == path.name[: -len(".json")]
        assert path.with_name(path.name[: -len(".json")] + ".meta.json").is_file()
    after = _contents(raw)
    for key in ("zip", "damaged", "empty", "not_a_capture"):
        name = files[key].relative_to(raw).as_posix()
        assert after[name] == before[name], key
    assert not [name for name in after if "tmp" in name]


def test_a_mismatched_file_is_left_and_listed(tmp_path):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    result = raw_compress.convert(raw, now=_quiet)
    listed = {item["file"]: item for item in result["mismatched_files"]}
    damaged = files["damaged"].relative_to(raw).as_posix()
    empty = files["empty"].relative_to(raw).as_posix()
    assert set(listed) == {damaged, empty}
    assert listed[damaged]["state"] == "sha_mismatch"
    assert listed[empty]["state"] == "empty"
    assert files["damaged"].read_bytes() == b"other bytes"
    assert not compressed_file(files["damaged"]).exists()
    assert raw_compress.main(["--raw-dir", str(raw)], now=_quiet) == 1


def test_a_dry_run_changes_no_file(tmp_path, capsys):
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    before = _snapshot(raw)
    assert raw_compress.main(["--raw-dir", str(raw), "--dry-run"], now=_quiet) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["dry_run"] and result["converted"] == 4 and result["bytes_saved"] > 0
    assert _snapshot(raw) == before


def _converted_once(tmp_path: Path) -> dict[str, bytes]:
    raw = tmp_path / "once" / "raw"
    _fixture_raw(raw)
    raw_compress.convert(raw, now=_quiet)
    return _contents(raw)


def test_a_run_stopped_by_its_limit_continues_to_the_same_result(tmp_path):
    expected = _converted_once(tmp_path)
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    first = raw_compress.convert(raw, limit=1, now=_quiet)
    assert first["converted"] == 1 and first["stopped"] == "limit 1 reached"
    second = raw_compress.convert(raw, limit=2, now=_quiet)
    assert second["converted"] == 2
    third = raw_compress.convert(raw, now=_quiet)
    assert third["converted"] == 1 and third["stopped"] is None
    assert _contents(raw) == expected
    again = raw_compress.convert(raw, now=_quiet)
    assert again["converted"] == 0 and again["resumed"] == 0
    assert _contents(raw) == expected


def test_a_run_killed_after_the_rename_finishes_the_file_next_time(
    tmp_path, monkeypatch
):
    expected = _converted_once(tmp_path)
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    real_unlink = Path.unlink
    calls = []

    def killed(self, *args, **kwargs):
        if self.name.endswith(".json") and not calls:
            calls.append(self)
            raise KeyboardInterrupt("killed between the rename and the removal")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", killed)
    with pytest.raises(KeyboardInterrupt):
        raw_compress.convert(raw, now=_quiet)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    stopped = calls[0]
    assert stopped.is_file() and compressed_file(stopped).is_file()
    result = raw_compress.convert(raw, now=_quiet)
    assert result["resumed"] == 1 and result["converted"] == 3
    assert _contents(raw) == expected


def test_a_run_killed_before_the_rename_leaves_the_plain_file(tmp_path):
    expected = _converted_once(tmp_path)
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    path = files["capture0"]
    # What a kill -9 between writing the temporary file and the rename leaves.
    stray = path.parent / f".{path.name}.gz{raw_compress.TMP_SUFFIX}"
    stray.write_bytes(b"\x1f\x8b half")
    compressed_file(files["capture1"]).write_bytes(b"\x1f\x8b half")
    result = raw_compress.convert(raw, now=_quiet)
    assert result["converted"] == 4 and result["resumed"] == 0
    assert _contents(raw) == expected


def test_a_failed_read_back_keeps_the_plain_file(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    monkeypatch.setattr(raw_compress, "_whole", lambda _path, _digest: False)
    result = raw_compress.convert(raw, sources=["mops"], now=_quiet)
    assert result["errors"] == 1 and result["converted"] == 0
    path = files["capture3"]
    assert path.is_file() and not compressed_file(path).exists()
    assert [p.name for p in path.parent.iterdir() if "tmp" in p.name] == []


def test_sources_limit_the_directories(tmp_path):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    result = raw_compress.convert(raw, sources=["tpex"], now=_quiet)
    assert result["converted"] == 1 and result["mismatched"] == 1
    assert not files["capture2"].exists() and files["capture0"].exists()


@pytest.mark.parametrize(
    "hour, minute, refused",
    [
        (21, 14, False),
        (21, 15, True),
        (21, 30, True),
        (23, 29, True),
        (23, 30, False),
        (11, 49, False),
        (11, 50, True),
        (12, 0, True),
        (12, 9, True),
        (12, 10, False),
        (13, 0, False),
        (13, 55, True),
        (23, 55, True),
        (0, 5, True),
        (3, 0, False),
    ],
)
def test_the_daily_and_news_windows_are_refused(tmp_path, hour, minute, refused):
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    before = _snapshot(raw)
    moment = datetime(2026, 12, 10, hour, minute, tzinfo=TAIPEI)
    problem = raw_compress.window_problem(moment, starting=True)
    assert (problem is not None) == refused
    code = raw_compress.main(["--raw-dir", str(raw)], now=lambda: moment)
    if refused:
        assert code == 2
        assert _snapshot(raw) == before
    else:
        assert code == 1  # the fixture's two mismatched files


def test_a_run_reaching_a_window_stops_before_the_next_file(tmp_path):
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    moments = iter([QUIET, QUIET, QUIET.replace(hour=21, minute=30)])
    result = raw_compress.convert(raw, now=lambda: next(moments, QUIET))
    assert result["scanned"] == 2
    assert "daily job" in result["stopped"]


def test_bad_arguments_are_refused(tmp_path, capsys):
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    for argv in (
        ["--raw-dir", str(tmp_path / "nowhere")],
        ["--raw-dir", str(raw), "--source", "../raw"],
        ["--raw-dir", str(raw), "--source", "nosuch"],
        ["--raw-dir", str(raw), "--limit", "0"],
    ):
        assert raw_compress.main(argv, now=_quiet) == 2, argv
        assert "refused" in json.loads(capsys.readouterr().out)


def test_the_converted_file_keeps_the_plain_files_mode(tmp_path):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    path = files["capture0"]
    os.chmod(path, 0o640)
    raw_compress.convert(raw, now=_quiet)
    assert compressed_file(path).stat().st_mode & 0o777 == 0o640


# --- review of PR #1444: two conversions, the lock, unreadable directories ---------


def _unpacked_sha(path: Path) -> str:
    return _sha(read_raw_bytes(str(path)))


def test_a_second_run_converting_the_same_file_meanwhile_leaves_it_whole(
    tmp_path, monkeypatch
):
    """Each run writes its own temporary file, so the .gz renamed into place is the one
    that run checked; the plain file goes only after the .gz reads back."""

    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    path = files["capture3"]  # mops: the only capture there
    real = raw_compress._whole
    inner = {}

    def whole(packed: Path, digest: str) -> bool:
        if raw_compress.TMP_SUFFIX in packed.name and not inner:
            monkeypatch.setattr(raw_compress, "_whole", real)
            inner["result"] = raw_compress.convert(raw, sources=["mops"], now=_quiet)
            monkeypatch.setattr(raw_compress, "_whole", whole)
        return real(packed, digest)

    monkeypatch.setattr(raw_compress, "_whole", whole)
    outer = raw_compress.convert(raw, sources=["mops"], now=_quiet)
    assert inner["result"]["converted"] == 1
    assert outer["converted"] + outer["errors"] == 1
    assert not path.exists()
    assert _unpacked_sha(path) == path.name[: -len(".json")]
    assert [p.name for p in path.parent.iterdir() if "tmp" in p.name] == []


def test_a_gz_changed_after_its_check_keeps_the_plain_file(tmp_path, monkeypatch):
    """The review's case: the temporary file is truncated after it was checked (another
    writer of the same inode).  The .gz is read back after the rename, so the plain file
    stays and the run reports an error; the next run converts it."""

    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    path = files["capture3"]
    content = path.read_bytes()
    real = raw_compress._whole

    def whole(packed: Path, digest: str) -> bool:
        checked = real(packed, digest)
        if raw_compress.TMP_SUFFIX in packed.name:
            packed.write_bytes(b"")
        return checked

    monkeypatch.setattr(raw_compress, "_whole", whole)
    result = raw_compress.convert(raw, sources=["mops"], now=_quiet)
    assert (result["converted"], result["errors"]) == (0, 1)
    assert "after the rename" in result["error_files"][0]["error"]
    assert path.read_bytes() == content
    monkeypatch.setattr(raw_compress, "_whole", real)
    again = raw_compress.convert(raw, sources=["mops"], now=_quiet)
    assert (again["converted"], again["errors"]) == (1, 0)
    assert _unpacked_sha(path) == path.name[: -len(".json")]


def test_a_second_conversion_of_the_directory_is_refused(tmp_path, capsys):
    import fcntl

    raw = tmp_path / "raw"
    _fixture_raw(raw)
    held = os.open(raw / raw_compress.LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        before = _snapshot(raw)
        assert raw_compress.main(["--raw-dir", str(raw)], now=_quiet) == 2
        refused = json.loads(capsys.readouterr().out)["refused"]
        assert "another conversion holds" in refused[0]
        assert _snapshot(raw) == before
        # A dry run writes nothing and takes no lock.
        assert raw_compress.main(["--raw-dir", str(raw), "--dry-run"], now=_quiet) == 1
    finally:
        os.close(held)
    assert raw_compress.main(["--raw-dir", str(raw)], now=_quiet) == 1  # mismatched


def test_a_stale_temporary_file_of_either_name_is_removed(tmp_path):
    raw = tmp_path / "raw"
    files = _fixture_raw(raw)
    path = files["capture0"]
    for suffix in ("", "-k3j9x_q1"):
        stray = path.parent / f".{path.name}.gz{raw_compress.TMP_SUFFIX}{suffix}"
        stray.write_bytes(b"\x1f\x8b half")
    raw_compress.convert(raw, now=_quiet)
    assert [p.name for p in path.parent.iterdir() if "tmp" in p.name] == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a 000 directory")
def test_a_directory_the_walk_cannot_read_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    _fixture_raw(raw)
    closed = raw / "twse" / "2026" / "12" / "09"
    closed.mkdir(parents=True)
    closed.chmod(0)
    try:
        result = raw_compress.convert(raw, now=_quiet)
    finally:
        closed.chmod(0o755)
    assert result["errors"] == 1
    assert result["error_files"][0]["file"] == str(closed)


def test_the_daily_window_comes_from_the_workflow_settings(monkeypatch):
    monkeypatch.setattr(
        raw_compress.workflow_config, "get", lambda key: ["15:00", "16:00"]
    )
    assert "daily job" in raw_compress.window_problem(QUIET)
    assert raw_compress.window_problem(QUIET.replace(hour=21, minute=40)) is None
