#!/usr/bin/env bash
# restore_drill.sh — prove that a nightly backup can be read back (GAP-02).
#
#   tools/restore_drill.sh climby-2026-12-07.dump.gpg "postgresql://…/climby_drill"
#
# Decrypts the file the "Database backup" workflow made, restores it into an
# EMPTY scratch database, and prints how many rows each main table has and how
# long it all took. It refuses a database that already has tables, so it can
# never be pointed at production by mistake and write over it.
#
# The passphrase is asked for by gpg, or read from BACKUP_PASSPHRASE if set.
# Needs gpg and a pg_restore at least as new as the server the dump came from.
set -euo pipefail

if [ $# -ne 2 ]; then
  echo "usage: $0 BACKUP.dump.gpg SCRATCH_DATABASE_URL" >&2
  exit 2
fi
backup=$1
target=$2

tables=$(psql "$target" -tAc "select count(*) from information_schema.tables where table_schema = 'public'")
if [ "$tables" != "0" ]; then
  echo "refusing: the target database already has $tables tables. Use a new, empty one." >&2
  exit 1
fi

umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
start=$(date +%s)

if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
  gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 \
      --output "$work/climby.dump" --decrypt "$backup" 3<<<"$BACKUP_PASSPHRASE"
else
  gpg --yes --quiet --output "$work/climby.dump" --decrypt "$backup"
fi

pg_restore --no-owner --no-privileges --exit-on-error --dbname "$target" "$work/climby.dump"

echo "rows per table:"
for t in users tasks scan_history problem_briefs focus_sessions family_links classrooms \
         classroom_members social_profiles friendships hold_entries; do
  printf '  %-18s %s\n' "$t" "$(psql "$target" -tAc "select count(*) from $t")"
done
echo "restored in $(( $(date +%s) - start )) s"
