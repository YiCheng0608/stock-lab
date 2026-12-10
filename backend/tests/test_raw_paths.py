"""Reading a stored capture by its ``payload_path`` after the Docker cutover (app.raw_paths, #342).

The cutover copies the Windows data directory's ``raw/`` into the volume and leaves the
database unchanged (decision 1 of #342), so every reader maps an old Windows path that does
not exist to the same relative path under ``STOCK_RAW_DIR``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

import worker.pipeline as pipeline
import worker.sources as sources
from app import config, raw_paths
from app.models import RawPayload
from app.raw_paths import payload_file
from test_instrument_lifecycle import _dormancy_market, pipeline_env  # noqa: F401
from worker import instrument_repair

ROOT = Path(__file__).resolve().parents[2]
LEGACY = r"C:\Users\YiCheng\stock-lab-data\raw"


def _legacy(path: Path, *, slash: str = "\\", prefix: str = LEGACY) -> str:
    """PATH, a file under the test's raw directory, written as the old Windows path."""

    relative = path.relative_to(config.RAW_DIR).parts
    return prefix.replace("\\", slash) + slash + slash.join(relative)


def _file(relative: str, content: bytes = b"{}") -> Path:
    path = Path(config.RAW_DIR, *relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_a_path_that_exists_is_read_as_it_is(tmp_path):
    here = tmp_path / "x.json"
    here.write_text("{}", encoding="utf-8")
    assert payload_file(str(here)) == here
    assert payload_file(here) == here


@pytest.mark.parametrize(
    "spelling",
    [
        {"slash": "\\"},
        {"slash": "/"},
        {"slash": "\\", "prefix": LEGACY.lower()},
        {"slash": "/", "prefix": LEGACY.upper()},
    ],
    ids=["backslash", "forward-slash", "lower-case", "upper-case"],
)
def test_an_old_windows_raw_path_is_read_under_stock_raw_dir(spelling):
    target = _file("tpex/2026/10/16/abc.json")
    stored = _legacy(target, **spelling)
    if sys.platform == "win32" and Path(stored).exists():
        pytest.skip("this machine has the old data directory itself")
    assert payload_file(stored) == target


def test_stock_stored_raw_dir_comes_before_stock_raw_dir(tmp_path, monkeypatch):
    stored = tmp_path / "real-raw"
    monkeypatch.setenv(raw_paths.STORED_RAW_DIR_ENV, str(stored))
    assert payload_file(LEGACY + r"\twse\a.json") == stored / "twse" / "a.json"


@pytest.mark.parametrize(
    "value",
    [
        "/elsewhere/raw/twse/a.json",
        LEGACY + r"x\twse\a.json",
        LEGACY + r"\..\stock.db",
        LEGACY + r"\twse\.\a.json",
        LEGACY + "\\",
        r"D:\Users\YiCheng\stock-lab-data\raw\twse\a.json",
    ],
)
def test_other_missing_paths_are_left_as_they_are(value):
    assert payload_file(value) == Path(value)


def test_an_empty_path_stays_one_no_reader_can_open():
    assert payload_file(None) == Path("")
    assert payload_file("") == Path("")


# Every reader of a stored capture's file goes through payload_file: the code under
# backend/app, backend/worker and tools/ never opens payload_path itself.  Nor does it
# read or test the file payload_file gives with Path methods (#1439): the file may be
# kept as ``<sha256>.json.gz``, which only read_raw_bytes / read_raw_file /
# raw_file_exists (app.raw_paths) find.
DIRECT = re.compile(r"(?:Path|open)\(\s*[\w.]*payload_path")
FILE_METHODS = r"\.(?:read_bytes|read_text|is_file|exists)\("
CHAINED = re.compile(
    r"payload_file\([^()]*(?:\([^()]*\))?[^()]*\)\s*"
    + FILE_METHODS
    + r"|open\(\s*payload_file\("
    + r"|payload_file\([^()]*(?:\([^()]*\))?[^()]*\)\s*\.open\("
)
# "path = payload_file(...)" and "path: Path = payload_file(...)".
ASSIGNED = re.compile(r"^\s*(\w+)\s*(?::[^=\n]+)?=\s*payload_file\(", re.MULTILINE)


def _readers() -> list[Path]:
    roots = [ROOT / "backend" / "app", ROOT / "backend" / "worker", ROOT / "tools"]
    return sorted(p for root in roots for p in root.rglob("*.py"))


def direct_reads(text: str) -> list[tuple[int, str]]:
    """Lines of TEXT reading a stored capture's file other than through app.raw_paths."""

    names = sorted(set(ASSIGNED.findall(text)))
    through = (
        re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")" + FILE_METHODS)
        if names
        else None
    )
    lines = text.splitlines()
    found = {
        number
        for number, line in enumerate(lines, start=1)
        if DIRECT.search(line)
        or CHAINED.search(line)
        or (through is not None and through.search(line))
    }
    # A call written over several lines: "payload_file(\n    x\n).read_bytes()".
    found.update(
        text.count("\n", 0, match.start()) + 1 for match in CHAINED.finditer(text)
    )
    return [(number, lines[number - 1].strip()) for number in sorted(found)]


def test_no_reader_opens_payload_path_directly():
    found = [
        f"{path.relative_to(ROOT).as_posix()}:{number}: {line}"
        for path in _readers()
        for number, line in direct_reads(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_scan_catches_a_direct_read():
    for line in (
        "payload = json.loads(Path(raw.payload_path).read_bytes())",
        'content = Path(capture.payload_path or "").read_bytes()',
        "with open(raw.payload_path, 'rb') as f:",
        "content = payload_file(raw.payload_path).read_bytes()",
        'text = payload_file(raw.payload_path).read_text(encoding="utf-8")',
        "with open(payload_file(row.payload_path), 'rb') as handle:",
        "with payload_file(row.payload_path).open('rb') as handle:",
        "elif not payload_file(raw.payload_path).is_file():",
        "if payload_file(str(row.payload_path)).exists():",
    ):
        assert direct_reads(line), line
    for text in (
        "    path = payload_file(row.payload_path)\n    content = path.read_bytes()\n",
        "    found = payload_file(p)\n    if found.is_file():\n",
        "    path: Path = payload_file(p)\n    data = path.read_bytes()\n",
        "    data = payload_file(\n        row.payload_path\n    ).read_bytes()\n",
    ):
        assert direct_reads(text), text
    for line in (
        "read_raw_bytes(raw.payload_path)",
        "read_raw_file(payload_file(raw.payload_path))",
        "raw_file_exists(payload_file(raw.payload_path))",
        "payload_path=str(payload.payload_path),",
        "    target = payload_file(row.payload_path)\n    other.read_bytes()\n",
    ):
        assert not direct_reads(line), line


# --- compressed captures (#1439) -------------------------------------------------


def _capture(name: str = "c", content: bytes = b'{"stat": "ok"}') -> tuple[Path, bytes]:
    """A capture's path ``<sha256>.json`` under the test's raw directory."""

    import hashlib

    digest = hashlib.sha256(content).hexdigest()
    path = Path(config.RAW_DIR, "twse", "2026", "12", "10", f"{digest}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path, content


def test_a_plain_and_a_compressed_capture_both_read():
    path, content = _capture()
    path.write_bytes(content)
    assert raw_paths.read_raw_bytes(str(path)) == content
    path.unlink()
    raw_paths.compressed_file(path).write_bytes(raw_paths.compress(content))
    assert raw_paths.read_raw_bytes(str(path)) == content
    assert raw_paths.raw_file_exists(path)
    assert raw_paths.stored_file(path) == path.with_name(path.name + ".gz")


def test_a_compressed_capture_under_an_old_windows_path_reads():
    path, content = _capture()
    raw_paths.compressed_file(path).write_bytes(raw_paths.compress(content))
    assert raw_paths.read_raw_bytes(_legacy(path)) == content


def test_the_plain_file_is_read_first():
    path, content = _capture()
    path.write_bytes(content)
    raw_paths.compressed_file(path).write_bytes(raw_paths.compress(b"other"))
    assert raw_paths.read_raw_bytes(str(path)) == content


def test_a_compressed_capture_hashes_to_its_row():
    """The row's sha256 is the uncompressed bytes' (#1439): decompressing gives them."""

    import hashlib

    path, content = _capture()
    sources.write_raw_file(path, content)
    packed = raw_paths.compressed_file(path)
    assert not path.exists() and packed.is_file()
    assert hashlib.sha256(packed.read_bytes()).hexdigest() != path.name[: -len(".json")]
    assert (
        hashlib.sha256(raw_paths.read_raw_bytes(str(path))).hexdigest()
        == (path.name[: -len(".json")])
    )
    # Level 6, mtime 0: the same content is always the same file.
    assert packed.read_bytes() == raw_paths.compress(content)


@pytest.mark.parametrize(
    "damage", [b"", b"not gzip at all", "truncated"], ids=["empty", "garbage", "cut"]
)
def test_a_damaged_gz_fails_and_names_its_file(damage):
    path, content = _capture()
    packed = raw_paths.compressed_file(path)
    if damage == "truncated":
        damage = raw_paths.compress(content * 50)[:-12]
    packed.write_bytes(damage)
    with pytest.raises(OSError) as raised:
        raw_paths.read_raw_bytes(str(path))
    assert str(packed) in str(raised.value)


def test_neither_file_is_file_not_found_for_the_stored_path():
    path, _content = _capture()
    with pytest.raises(FileNotFoundError) as raised:
        raw_paths.read_raw_bytes(str(path))
    assert str(path) in str(raised.value)
    assert not raw_paths.raw_file_exists(path)
    with pytest.raises(FileNotFoundError):
        raw_paths.read_raw_bytes(None)


def test_a_zip_and_a_meta_are_never_looked_for_compressed(tmp_path):
    for name in ("a.zip", "a.meta.json"):
        target = tmp_path / name
        raw_paths.compressed_file(target).write_bytes(raw_paths.compress(b"x"))
        assert not raw_paths.raw_file_exists(target)
        with pytest.raises(FileNotFoundError):
            raw_paths.read_raw_file(target)


def _move_to_legacy_paths(db, monkeypatch) -> list[RawPayload]:
    # pipeline_env captures into its own raw directory; that is STOCK_RAW_DIR here.
    monkeypatch.setattr(config, "RAW_DIR", sources.RAW_DIR)
    rows = db.query(RawPayload).all()
    for row in rows:
        row.payload_path = _legacy(Path(row.payload_path))
    db.flush()
    return rows


def test_dormancy_is_judged_from_quote_tables_stored_under_the_old_path(
    pipeline_env,  # noqa: F811
    monkeypatch,
):
    """review H2 (b): before #342 every table under an old path was unreadable, so 60
    sessions of dormancy were `unverifiable` for about three months."""

    with pipeline_env() as db:
        sessions, ids, records, evidence = _dormancy_market(db)
        rows = _move_to_legacy_paths(db, monkeypatch)
        assert rows and all(not Path(row.payload_path).exists() for row in rows)
        plan = pipeline.plan_instrument_status(db, records, evidence)
        tpex = plan["exchanges"]["TPEx"]
        assert tpex["dormancy"]["status"] == "checked"
        assert tpex["dormant_symbols"] == ["4804"]
        assert tpex["unreadable_quote_tables"] == 0


def test_an_unreadable_quote_table_is_counted_in_the_summary(
    pipeline_env,  # noqa: F811
):
    with pipeline_env() as db:
        sessions, ids, records, evidence = _dormancy_market(db)
        gone = (
            db.query(RawPayload)
            .filter(RawPayload.data_as_of == sessions[10].isoformat())
            .one()
        )
        raw_paths.stored_file(gone.payload_path).unlink()
        plan = pipeline.plan_instrument_status(db, records, evidence)
        tpex = plan["exchanges"]["TPEx"]
        assert plan["changes"] == []
        assert tpex["dormancy"] == {
            "status": "unverifiable",
            "reason": "unreadable quote table",
        }
        assert tpex["unreadable_quote_tables"] == 1
        assert tpex["unreadable_raw_payload_ids"] == [gone.id]


def test_the_collector_reads_back_a_capture_stored_under_the_old_path():
    """What data-check reads (tools/ops/data_check.py goes through instrument_repair._load)."""

    import hashlib

    content = b'{"stat": "ok"}'
    target = _file("twse/2026/10/30/x.json", content)
    raw = RawPayload(
        id=7,
        source="twse",
        endpoint="x",
        payload_path=_legacy(target),
        sha256=hashlib.sha256(content).hexdigest(),
        data_as_of="2026-10-30",
    )
    assert instrument_repair._load(raw) == {"stat": "ok"}


def test_data_check_maps_old_paths_to_the_real_raw_dir_not_its_scratch(tmp_path):
    """data_check points STOCK_RAW_DIR at its scratch directory (nothing it fetches may land in
    the watchdog's data directory); the captures it reads are still the real ones."""

    real = tmp_path / "data" / "raw"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    code = (
        "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]);"
        "import data_check; data_check._prepare(Path(sys.argv[2]));"
        "from app import config, raw_paths;"
        "print(config.RAW_DIR); print(raw_paths.payload_file(sys.argv[3]))"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("STOCK_") and k != "PYTHONPATH"
    }
    env.update(STOCK_DATA_DIR=str(tmp_path / "data"), STOCK_RAW_DIR=str(real))
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(ROOT / "tools" / "ops"),
            str(scratch),
            LEGACY + r"\twse\2026\a.json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert Path(out[0]) == scratch / "raw"
    assert Path(out[1]) == real / "twse" / "2026" / "a.json"


def test_stored_raw_dir_follows_the_config_defaults():
    from test_data_check import data_check

    stored_raw_dir = data_check.stored_raw_dir
    assert stored_raw_dir({"STOCK_RAW_DIR": "/r"}) == "/r"
    assert Path(stored_raw_dir({"STOCK_DATA_DIR": "/d"})) == Path("/d") / "raw"
    assert Path(stored_raw_dir({})) == ROOT / "data" / "raw"


def test_windows_paths_keep_their_parts():
    assert raw_paths.legacy_relative(LEGACY + r"\twse\2026\a.json").parts == (
        "twse",
        "2026",
        "a.json",
    )
    assert PureWindowsPath(LEGACY).name == "raw"


def test_a_plain_file_removed_before_it_opens_is_read_from_its_gz(monkeypatch):
    """tools/ops/raw_compress.py removes the plain file once the .gz is whole; a reader
    that saw the plain file a moment before reads the .gz."""

    path, content = _capture()
    path.write_bytes(content)
    raw_paths.compressed_file(path).write_bytes(raw_paths.compress(content))
    real = open

    def converted_meanwhile(file, *args, **kwargs):
        if Path(file) == path:
            path.unlink()
        return real(file, *args, **kwargs)

    monkeypatch.setattr(raw_paths, "open", converted_meanwhile, raising=False)
    assert raw_paths.read_raw_bytes(str(path)) == content


def test_an_empty_plain_file_beside_a_whole_gz_reads_the_gz():
    path, content = _capture()
    path.write_bytes(b"")
    raw_paths.compressed_file(path).write_bytes(raw_paths.compress(content))
    assert raw_paths.read_raw_bytes(str(path)) == content
    raw_paths.compressed_file(path).unlink()
    assert raw_paths.read_raw_bytes(str(path)) == b""
