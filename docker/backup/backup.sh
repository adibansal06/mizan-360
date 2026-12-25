#!/usr/bin/env bash
# Nightly database dump, kept for 7 days. The daily disk snapshot copies these off the server.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
dir=${BACKUP_DIR:-/var/backups/mizan}
mkdir -p "$dir"
file="$dir/mizan-$(date -u +%Y%m%dT%H%M%SZ).dump"
trap 'rm -f "$file.part"' EXIT # a failed dump leaves nothing behind
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  pg_dump -U mizan -Fc mizan >"$file.part"
[ -s "$file.part" ]
mv "$file.part" "$file"
find "$dir" -name 'mizan-*.dump' -mtime +6 -delete
echo "Saved $file"
