"""唯讀：5 個 PR 在這份副本裡有沒有對應的資料。"""
import json, sqlite3
db = sqlite3.connect("file:/db/stock.db?mode=ro", uri=True)
db.execute("PRAGMA query_only=1")
def q(title, sql, *a):
    print("##", title); print("   ", " ".join(sql.split()), a or "")
    for r in db.execute(sql, a): print("   ", r)
q("題材 networking-equipment（#1967）", "SELECT * FROM theme_groups WHERE id LIKE '%networking-equipment%' OR name LIKE '%網通設備%'")
q("它的成員", """SELECT i.exchange, i.symbol, i.name, m.role, m.valid_from, m.valid_to FROM group_memberships m
 JOIN instruments i ON i.id=m.instrument_id JOIN theme_groups g ON g.id=m.group_id WHERE g.name LIKE '%網通設備%'""")
q("它的分數", """SELECT s.trading_date, s.rank, s.eligible_members, s.score FROM group_daily_scores s
 JOIN theme_groups g ON g.id=s.group_id WHERE g.name LIKE '%網通設備%' ORDER BY 1""")
print("## 美股指數被退的列（#1889），data_quality 有 rejected_rows 的")
n = 0
for d, k, c in db.execute("SELECT as_of_date, entity_key, checks_json FROM data_quality WHERE checks_json LIKE '%rejected_rows%' AND as_of_date>='2026-12-20' ORDER BY 1"):
    rows = (json.loads(c) or {}).get("rejected_rows")
    if rows: n += 1; print("   ", d, k, rows)
print("    非空的筆數", n)
print("## 執行紀錄裡 ADR 被退的列")
for i, t, d, s, m in db.execute("SELECT id, run_type, run_date, status, metadata_json FROM ingestion_runs WHERE run_date>='2026-12-24' AND run_type LIKE '%adr%' ORDER BY 1"):
    try: a = (json.loads(m) or {}).get("adrs") or {}
    except Exception as e: a = {"error": repr(e)}
    print("   ", i, t, d, s, {k: v.get("rejected_rows") for k, v in a.items() if isinstance(v, dict)})
q("除權息預告原檔（#1945）", """SELECT source, endpoint, count(*), max(collected_at) FROM raw_payloads
 WHERE endpoint LIKE '%exright%' OR endpoint LIKE '%TWT48U%' GROUP BY 1,2""")
q("12/29 以後的除權息", "SELECT a.action_date, a.action_type, i.exchange, i.symbol FROM corporate_actions a JOIN instruments i ON i.id=a.instrument_id WHERE a.action_date>='2026-12-29' ORDER BY 1")
