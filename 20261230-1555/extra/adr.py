"""唯讀：美股 ADR／指數執行紀錄裡被退的列（#1889）。"""
import json, sqlite3, sys
sys.path.insert(0, "/app/backend")
from app.packed_json import unpack as _u
unpack = lambda v: json.loads(_u(v)) if v else {}
db = sqlite3.connect("file:/db/stock.db?mode=ro", uri=True); db.execute("PRAGMA query_only=1")
def find(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "rejected_rows" and v: yield path, v
            else: yield from find(v, f"{path}.{k}")
    elif isinstance(x, list):
        for n, v in enumerate(x): yield from find(v, f"{path}[{n}]")
SQL = "SELECT id, run_type, run_date, status, metadata_json FROM ingestion_runs WHERE run_date>='2026-12-24' AND (run_type LIKE 'us_adr%' OR run_type LIKE 'us_index%') ORDER BY id"
print(SQL); last = {}
for i, t, d, s, m in db.execute(SQL):
    m = unpack(m) or {}
    print(i, t, d, s, "rejected:", json.dumps(list(find(m)), ensure_ascii=False)[:300]); last[t] = m
for t, m in last.items(): print("== 最後一次", t, json.dumps(m, ensure_ascii=False)[:1800])
