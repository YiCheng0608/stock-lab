# #1685 AC-4：正式 DB 唯讀副本試跑 BZ1

- 副本：2026-12-20 以 copy_db.py 從 stock-lab_stock-data（:ro）複製到 task-1685_dbcopy volume；最新交易日 2026-12-18，alembic 0080_notify_sends。
- `BZ1/`：凍結入口 `forward_watch.py --watch BZ1`（起日 2026-12-20）。副本最新交易日在起日之前，0 日、樣本不足、exit 0。
- `diag-since-20261201/`：診斷用，不是凍結入口。`run_watch(since=2026-12-01)`（測試專用參數）確認起日前後池與因子足夠：13 個訊號日都有池、平均 40 檔，`eps_growth_yield_raw`（去年同季）有值 100%、`revenue_yoy` 99.4%。
