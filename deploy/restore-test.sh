#!/bin/sh
# Monthly restore drill (run on the server, from deploy/):
#   ./restore-test.sh
# Restores the newest dump into a throwaway database inside the postgres
# container, compares row counts with the live database, drops the throwaway.
set -u
BACKUPS="${DATA_DIR:-/srv/us-screener}/backups"
TMPDB="restore_test_$$"
TABLES="users sessions watchlists watchlist_items"
DC="docker compose exec -T postgres"

latest=$(ls -1t "$BACKUPS"/users-*.dump 2>/dev/null | head -n1)
[ -n "$latest" ] || { echo "FAIL  no dump found in $BACKUPS"; exit 1; }
echo "dump: $latest ($(date -r "$latest" -u +%Y-%m-%dT%H:%MZ))"

cleanup() { $DC psql -U screener -d postgres -qc "DROP DATABASE IF EXISTS $TMPDB" >/dev/null 2>&1; }
trap cleanup EXIT

$DC psql -U screener -d postgres -qc "CREATE DATABASE $TMPDB" || { echo "FAIL  cannot create throwaway database"; exit 1; }
$DC pg_restore -U screener -d "$TMPDB" --no-owner < "$latest" || { echo "FAIL  pg_restore reported errors"; exit 1; }

count() { $DC psql -U screener -d "$1" -tAc "SELECT count(*) FROM $2" 2>/dev/null | tr -d '\r '; }
bad=0
for t in $TABLES; do
  a=$(count screener "$t"); b=$(count "$TMPDB" "$t")
  if [ -z "$b" ]; then echo "FAIL  $t missing in restored copy"; bad=1
  elif [ "$a" = "$b" ]; then echo "ok    $t: live=$a restored=$b"
  else echo "DIFF  $t: live=${a:-?} restored=$b (live may have changed since the dump)"; bad=1; fi
done
if [ "$bad" = 0 ]; then echo "PASS  restore test"; else echo "FAIL  restore test (a DIFF right after a busy day may just be new rows since 03:15 UTC; a missing table is real)"; exit 1; fi
