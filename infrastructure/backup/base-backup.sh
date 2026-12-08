#!/bin/bash
set -euo pipefail
umask 077
root=/var/lib/library-backup/base
exec 9>"$root/.lock"
flock -n 9
run=$(mktemp -d "$root/.incoming-XXXXXXXX")
success=0
trap 'printf "%s\n" "$success" > "$root/.last-result.tmp"; mv -T "$root/.last-result.tmp" "$root/last-result"' EXIT
df -h "$root"
timeout 50m ssh -F /etc/library-backup/ssh_config backup-vm2 backup > "$run/base.tar"
mkdir "$run/data"
tar -xf "$run/base.tar" -C "$run/data"
docker run --rm --pull never --network none --memory 128m --tmpfs /var/lib/postgresql/data:rw,noexec,nosuid,size=1m --mount "type=bind,src=$run/data,dst=/backup,readonly" postgres:16 pg_verifybackup /backup
# Keep the verified plain backup. The tar is an intermediate file of this run.
rm -- "$run/base.tar"
date +%s > "$run/completed-at"
sync -f "$run"
destination="$root/$(date -u +%Y%m%dT%H%M%SZ)-${run##*-}"
mv -T -- "$run" "$destination"
sync -f "$root"
success=1
printf 'Verified backup: %s\n' "$destination"
