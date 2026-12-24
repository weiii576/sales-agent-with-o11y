#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: $0 <https address of the site>" >&2
  exit 2
fi

url="$1"
plain_url="http://${url#https://}"
failures=0

while IFS='|' read -r expected address description; do
  status="$(curl -sS --retry 2 --max-time 30 -o /dev/null -w '%{http_code}' "$address" || true)"
  if [ "$status" = "$expected" ]; then
    echo "ok    $description: $status"
  else
    echo "WRONG $description: $status, expected $expected"
    failures=$((failures + 1))
  fi
done <<CHECKS
200|$url/|chat page
301|$plain_url/|plain HTTP redirects to HTTPS
404|$url/healthz|health route from the internet
404|$url/internal/admin/overview|admin API from the internet
307|$url/admin|admin console without a session
CHECKS

stream="$(curl -sSN --max-time 120 -X POST -H 'Content-Type: application/json' -d '{"message":"耳機保固多久？"}' "$url/api/chat" | tr -d '\r' || true)"
if grep -q '^event: final$' <<<"$stream" && ! grep -q '^event: error$' <<<"$stream"; then
  echo "ok    chat answered: $(grep -A1 '^event: final$' <<<"$stream" | tail -1 | cut -c1-200)"
else
  echo "WRONG chat did not stream a final answer: $(tail -c 300 <<<"$stream")"
  failures=$((failures + 1))
fi

if [ "$failures" -gt 0 ]; then
  echo "$failures smoke checks failed. The new version is live. Read make aws-logs PROCESS=api and PROCESS=web." >&2
  exit 1
fi
