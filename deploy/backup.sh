#!/bin/sh
# Nightly pg_dump of the user database (accounts, watchlists) at 03:15 UTC,
# kept RETENTION_DAYS days. Runs forever inside the `backup` container.
# Custom format (-Fc) is already zlib-compressed, so no extra gzip.
# Also dumps once on start if there is no dump from the last 20 hours.
set -u
OUT=/backups
KEEP=${RETENTION_DAYS:-14}

dump() {
  f="$OUT/users-$(date -u +%Y%m%d-%H%M%S).dump"
  if pg_dump -Fc -Z 6 -f "$f.part"; then
    mv "$f.part" "$f"
    echo "$(date -u) backup ok: $f ($(wc -c < "$f") bytes)"
  else
    rm -f "$f.part"
    echo "$(date -u) BACKUP FAILED" >&2
  fi
  find "$OUT" -name 'users-*.dump' -mtime +"$KEEP" -delete
}

# wait for the database
until pg_isready -q; do sleep 5; done

if [ -z "$(find "$OUT" -name 'users-*.dump' -mmin -1200 2>/dev/null | head -n1)" ]; then dump; fi

while true; do
  now=$(date -u +%s)
  next=$(( now - now % 86400 + 3*3600 + 15*60 ))
  [ "$next" -le "$now" ] && next=$(( next + 86400 ))
  sleep $(( next - now ))
  dump
done
