"""compare.py OLD NEW KEY...: each key's five files, old against new.

tables.json field by field without the time, the memory, the command and the
commit (and the copy's file time); summary.md without the lines that print
them; the csv files byte for byte.  Exit 1 on any difference."""
import json, sys
from pathlib import Path

VOLATILE = ("command", "tool_commit", "elapsed_seconds", "peak_memory_gb")
LINES = ("- 副本：", "- 耗時 ", "- 重現：")

def leaves(x, at=""):
    if isinstance(x, dict) and x:
        for k, v in x.items():
            yield from leaves(v, f"{at}.{k}")
    elif isinstance(x, list) and x:
        for i, v in enumerate(x):
            yield from leaves(v, f"{at}[{i}]")
    else:
        yield at, repr(x)

def tables(path):
    t = json.loads(path.read_text(encoding="utf-8"))
    for k in VOLATILE:
        t.pop(k, None)
    t.get("copy", {}).pop("mtime", None)
    return dict(leaves(t))

old, new, bad = Path(sys.argv[1]), Path(sys.argv[2]), 0
for key in sys.argv[3:]:
    a, b = tables(old / key / "tables.json"), tables(new / key / "tables.json")
    differ = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    print(f"{key} tables.json: {len(a)} fields, {len(differ)} differ", *differ[:20])
    bad += len(differ)
    s = [[l for l in (r / key / "summary.md").read_text(encoding="utf-8").splitlines() if not l.startswith(LINES)] for r in (old, new)]
    names = [n for n in ("equity.csv", "picks.csv", "trades.csv") if (old / key / n).exists() or (new / key / n).exists()]
    same = {"summary.md": s[0] == s[1], **{n: (old / key / n).read_bytes() == (new / key / n).read_bytes() for n in names}}
    print(f"{key} " + ", ".join(f"{n} {'same' if ok else 'DIFFER'}" for n, ok in same.items()))
    bad += sum(not ok for ok in same.values())
sys.exit(bool(bad))
