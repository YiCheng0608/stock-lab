"""#2031 AC-4: REVF's lists on a copy's last 20 sessions, names and missing values only; no
return is computed.  The ranking (round10_research.plan) and the swap (forward_watch.f2_screen_lists).
names.py <db> <out dir> <calendar days read before the latest session, or all>"""
import csv, json, sys, time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, "/app/tools/research")
import forward_watch as fw
r10, pr = fw.r10, fw.pr
began = time.monotonic()
db, out = Path(sys.argv[1]), Path(sys.argv[2])
latest = date.fromisoformat(pr.copy_facts(db)["latest"])
start = r10.LOAD_FROM if sys.argv[3] == "all" else latest - timedelta(days=int(sys.argv[3]))
ctx = r10.load(db, start, latest, out / "raw")
last = len(ctx.panel.sessions)  # the last session is a signal date here too
first = last - 20 + 1
plan = r10.plan(ctx, {**fw.definition("F2"), "top": 25}, "F2", first, last)
made = fw.f2_screen_lists(ctx, plan, first, last)
days = {ctx.panel.sessions[at].isoformat(): [] for at in range(first - 1, last)}
for row in made.rows: days[row["signal_date"]].append(row)
lines = []
for day, rows in days.items():
    status = Counter(r["status"] for r in rows)
    lines.append({"date": day, "ranks": len(rows), "out": status["換出"],
                  "missing": sum(r["revenue_yoy"] is None for r in rows[:20]),
                  "in": status["遞補"], "held": status["留下"] + status["遞補"],
                  "out_symbols": " ".join(r["symbol"] for r in rows if r["status"] == "換出"),
                  "missing_symbols": " ".join(r["symbol"] for r in rows[:20] if r["revenue_yoy"] is None)})
with open(out / "names.csv", "w", newline="", encoding="utf-8") as handle:
    w = csv.DictWriter(handle, fieldnames=list(lines[0])); w.writeheader(); w.writerows(lines)
print(json.dumps({"latest": str(latest), "start": str(start), "sessions": len(ctx.panel.sessions), "days": len(lines), "coverage": made.coverage, "seconds": round(time.monotonic() - began, 1)}, ensure_ascii=False))
