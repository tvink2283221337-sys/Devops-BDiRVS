#!/bin/bash
set -euo pipefail
[[ ${1:-} == --approved-primary-restart ]]
container=postgres-standby
data=/opt/library/postgres-standby/data
configured="$data/postgresql.auto.conf"
config_snapshot=$(mktemp -d /etc/library-backup/before-archive-XXXXXXXX)
sql() { docker exec -u postgres "$container" psql -XAtw -d postgres -v ON_ERROR_STOP=1 -c "$1"; }
[[ $(sql "SELECT NOT pg_is_in_recovery() AND EXISTS (SELECT FROM pg_stat_replication WHERE client_addr = '192.168.56.11' AND state = 'streaming')") == t ]]
[[ $(docker inspect -f '{{range .Mounts}}{{println .Source .Destination}}{{end}}' "$container") == *"$data /var/lib/postgresql/data"* ]]
if [[ $(sql "SELECT current_setting('archive_mode') || ':' || current_setting('archive_timeout')") == on:5min ]] &&
   [[ $(sql 'SHOW archive_command') == 'bash pg_wal/library-archive/archive-wal.sh "%p" "%f"' ]]; then
    echo 'Archive settings already active'
    exit 0
fi
test -x "$data/pg_wal/library-archive/archive-wal.sh"
cp -a "$configured" "$config_snapshot/"
rollback() {
    local code=$?
    trap - ERR
    echo "Restoring previous settings from $config_snapshot" >&2
    cp -a "$config_snapshot/postgresql.auto.conf" "$configured.rollback"
    mv -T "$configured.rollback" "$configured"
    if [[ ${restart_attempted:-0} == 1 ]]; then
        docker restart -t 30 "$container" || docker start "$container"
    fi
    exit "$code"
}
trap rollback ERR
sql "ALTER SYSTEM SET archive_command TO 'bash pg_wal/library-archive/archive-wal.sh \"%p\" \"%f\"'"
sql 'ALTER SYSTEM SET archive_timeout TO 300'
sql 'ALTER SYSTEM SET archive_mode TO on'
restart_attempted=1
docker restart -t 30 "$container"
for ((attempt=0; attempt<60; attempt++)); do
    if result=$(sql "SELECT NOT pg_is_in_recovery() AND current_setting('archive_mode') = 'on' AND current_setting('archive_timeout') = '5min'" 2>/dev/null) && [[ $result == t ]]; then
        trap - ERR
        echo "Primary ready with WAL archiving. Previous configuration stored in $config_snapshot"
        exit 0
    fi
    sleep 1
done
false
