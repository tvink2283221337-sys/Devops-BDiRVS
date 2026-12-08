#!/bin/bash
set -euo pipefail
umask 077
started=$SECONDS
backup_id=${1:?Usage: restore-pitr.sh BACKUP_ID TARGET_UTC TIMELINE [PROBE_ID]}
target=${2:?Specify a UTC timestamp}
timeline=${3:?Specify the source timeline in decimal}
probe=${4:-}
[[ $backup_id =~ ^[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{8}$ ]]
[[ $target =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?Z$ ]]
[[ $timeline =~ ^[1-9][0-9]*$ ]]
[[ -z $probe || $probe =~ ^[a-zA-Z0-9_]+$ ]]
root=/var/lib/library-backup
backup="$root/base/$backup_id/data"
test -f "$root/base/$backup_id/completed-at"
test -f "$backup/backup_manifest"
id="library-pitr-$(date -u +%Y%m%dT%H%M%SZ)-$$"
volume="$id-data"
printf 'container=%s volume=%s target=%s\n' "$id" "$volume" "$target"
docker volume create --label library.purpose=pitr "$volume"
docker run --name "$id-prepare" --pull never --network none --memory 160m \
    --mount "type=volume,src=$volume,dst=/var/lib/postgresql/data" \
    --mount "type=bind,src=$backup,dst=/backup,readonly" \
    --mount "type=bind,src=$root/wal,dst=/archive,readonly" \
    postgres:16 bash -euc '
        pg_verifybackup /backup
        base=/var/lib/postgresql/data
        install -d -m 0700 "$base/data" "$base/archive"
        cp -a /backup/. "$base/data/"
        find /archive -maxdepth 1 -type f ! -name ".*" -exec cp -t "$base/archive" -- {} +
        cd "$base/data"
        rm -f standby.signal
        : > postgresql.auto.conf
        printf "local all all trust\n" > pg_hba.conf
        touch recovery.signal
        chown -R postgres:postgres "$base/data" "$base/archive"
        chmod 0700 "$base/data" "$base/archive"
    '
docker run -d --name "$id" --pull never --network none --memory 240m \
    --mount "type=volume,src=$volume,dst=/var/lib/postgresql/data" \
    -e PGDATA=/var/lib/postgresql/data/data postgres:16 postgres \
    -c "restore_command=cp /var/lib/postgresql/data/archive/%f %p" \
    -c "recovery_target_time=${target%Z}+00" -c "recovery_target_timeline=$timeline" \
    -c recovery_target_action=promote -c archive_mode=off \
    -c "listen_addresses=" -c shared_buffers=32MB
while (( SECONDS - started < 3600 )); do
    if [[ $(docker inspect -f '{{.State.Running}}' "$id") != true ]]; then
        docker logs "$id" >&2
        exit 1
    fi
    state=$(docker exec -u postgres "$id" psql -XAtw -d postgres -c 'SELECT pg_is_in_recovery()' 2>/dev/null || true)
    if [[ $state == f ]]; then
        databases=$(docker exec -u postgres "$id" psql -XAtw -d postgres -v ON_ERROR_STOP=1 -c \
            "SELECT datname FROM pg_database WHERE datname IN ('users_db','catalog_db','lending_db') ORDER BY 1")
        [[ $databases == $'catalog_db\nlending_db\nusers_db' ]]
        printf '%s\n' "$databases"
        if [[ -n $probe ]]; then
            result=$(docker exec -u postgres "$id" psql -XAtw -d postgres -v ON_ERROR_STOP=1 -c \
                "SELECT marker FROM library_pitr_probe.markers WHERE run_id = '$probe' ORDER BY marker")
            [[ $result == before ]] || { printf 'Unexpected probe result: %s\n' "$result" >&2; exit 1; }
            printf 'Probe %s: before present, after absent\n' "$probe"
        fi
        printf 'rto_seconds=%s container=%s\n' "$((SECONDS - started))" "$id"
        exit 0
    fi
    sleep 1
done
docker logs "$id" >&2
exit 1
