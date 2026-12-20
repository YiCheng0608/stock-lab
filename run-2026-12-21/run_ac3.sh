#!/bin/bash
# #1712 AC-3: copy the production DB read-only into task-1712_copy, run TZS/TZT/TZW, delete the copy.
set -u
cd /Users/yichengchen/orca/workspaces/stock-lab/task-1712-tz-forward
T=/Users/yichengchen/t1712
OUT=$T/run
mkdir -p "$OUT"
GIT_RO=(-v "$(git rev-parse --git-common-dir):/repo.git:ro" -v "$T/gitfile:/app/.git:ro")
IMG="$(docker inspect -f '{{.Config.Image}}' stock-lab-api-1)"
echo "== df before"; df -h /System/Volumes/Data | tail -1
echo "== start $(date '+%F %T')"
docker volume create task-1712_copy >/dev/null
docker run --rm --network none -u 0 -v task-1712_copy:/out "$IMG" chown 1000:1000 /out
t0=$(date +%s)
docker run --rm --network none \
  -v stock-lab_stock-data:/data:ro -v task-1712_copy:/out \
  -v "$PWD/tools/ops/copy_db.py":/t/copy_db.py:ro \
  "$IMG" python /t/copy_db.py --src /data/stock.db --dest /out
echo "== copy $(( $(date +%s) - t0 )) s"
for key in TZS TZT TZW; do
  mkdir -p "$OUT/$key"
  t1=$(date +%s)
  docker run --rm --network none --memory 4g --memory-swap 4g --name research-1712-tz \
    -v task-1712_copy:/db:ro -v "$PWD":/app:ro "${GIT_RO[@]}" -v "$OUT/$key":/out \
    task-1712-backend:latest python -B tools/research/forward_watch.py \
    --db /db/stock.db --watch "$key" --out /out 2>&1 | tee "$OUT/$key.log"
  echo "== $key exit ${PIPESTATUS[0]} wall $(( $(date +%s) - t1 )) s"
done
docker volume rm task-1712_copy
echo "== volumes after"; docker volume ls | grep task-1712 || true
echo "== df after"; df -h /System/Volumes/Data | tail -1
echo "== end $(date '+%F %T')"
