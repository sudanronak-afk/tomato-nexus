#!/usr/bin/env bash
# Dumps the database every night at 02:30 India time and keeps KEEP_DAYS files. A dump is moved into place only when complete.
set -uo pipefail
umask 077
dump() {
  local f="/backups/nexus-$(date -u +%Y%m%dT%H%M%SZ).dump"
  if pg_dump -h postgres -U nexus -d nexus -Fc -f "$f.part" && pg_restore -l "$f.part" >/dev/null; then
    mv "$f.part" "$f" && echo "backup written: $f"
    find /backups -name 'nexus-*.dump' -mtime "+${KEEP_DAYS:-7}" -delete
  else
    rm -f "$f.part"; echo "backup FAILED" >&2; return 1
  fi
}
if [ "${1:-}" = now ]; then dump; exit; fi
while true; do
  next=$(date -u -d "21:00" +%s); now=$(date -u +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now)); dump
done
