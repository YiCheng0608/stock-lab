#!/bin/bash
# timing.sh <theme>...: per theme and request: restart this ticket's api, wait for health, 1 cold GET, then 5 warm GETs, one at a time.
cd /Users/yichengchen/orca/workspaces/stock-lab/task-1886-real-verify || exit 1
V="$PWD/.local/verify"; OUT="$(cat "$V/current")"; set -a; . "$V/ports"; set +a
A="http://127.0.0.1:$API_PORT"; R="$OUT/extra/theme-timing.tsv"
printf 'theme\trequest\trun\thttp\tseconds\tbytes\ttime\n' > "$R"
docker ps --format '{{.Names}} {{.Status}}'; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}'; uptime
for t in "$@"; do for kind in members news; do
  case $kind in members) p="/api/themes/$t/members?page=1&page_size=30&sort=turnover";; news) p="/api/news?theme_id=$t&limit=10";; esac
  docker compose -p task-1886-verify restart api >/dev/null 2>&1
  curl -fsS -o /dev/null --retry 90 --retry-delay 1 --retry-connrefused --retry-all-errors "$A/api/health" 2>/dev/null || { echo "api not ready"; exit 1; }
  for run in cold warm1 warm2 warm3 warm4 warm5; do
    printf '%s\t%s\t%s\t%s\t%s\n' "$t" "$kind" "$run" "$(curl -s -o "$OUT/extra/$kind-$t.json" -w '%{http_code}\t%{time_total}\t%{size_download}' "$A$p")" "$(TZ=UTC-8 date +%T)" >> "$R"
  done
done; done
cat "$R"
docker logs task-1886-verify-api-1 2>&1 | grep '"kind":"api_timing"' | grep -E '"route":"/api/(news|themes/\{theme_id\}/members)"' | tail -36 > "$OUT/extra/theme-timing-api.jsonl"
wc -l "$OUT/extra/theme-timing-api.jsonl"; uptime
