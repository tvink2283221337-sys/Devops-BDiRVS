#!/bin/bash
# Run as vagrant on VM1, using the post-failover Ansible SSH keys.
set -euo pipefail
backup=${1:?Specify the ID of a verified VM3 backup made after archive activation}
[[ $backup =~ ^[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{8}$ ]]
run="pitr_$(date -u +%Y%m%dT%H%M%SZ)_$$"
on_vm() {
    local vm=$1 host=$2
    shift 2
    ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 \
        -i "$HOME/.ssh/library_$vm" "vagrant@$host" "$@"
}
primary() {
    on_vm vm2 192.168.56.12 sudo docker exec -i -u postgres postgres-standby \
        psql -XAtw -d postgres -v ON_ERROR_STOP=1
}
storage() {
    on_vm vm3 192.168.56.13 "$@"
}
wait_for_wal() {
    local wal=$1
    [[ $wal =~ ^[0-9A-F]{24}$ ]]
    local start=$SECONDS
    while ! storage sudo test -s "/var/lib/library-backup/wal/$wal"; do
        (( SECONDS - start < 900 )) || return 1
        sleep 5
    done
}
storage sudo test -r "/var/lib/library-backup/base/$backup/data/backup_manifest"
timeline=$(primary <<'SQL'
SELECT timeline_id FROM pg_control_checkpoint()
WHERE NOT pg_is_in_recovery() AND current_setting('archive_mode') = 'on';
SQL
)
[[ $timeline =~ ^[1-9][0-9]*$ ]]
printf 'probe=%s backup=%s timeline=%s\n' "$run" "$backup" "$timeline"
first=$(primary <<SQL
CREATE SCHEMA IF NOT EXISTS library_pitr_probe;
CREATE TABLE IF NOT EXISTS library_pitr_probe.markers (
    run_id text NOT NULL, marker text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, marker)
);
INSERT INTO library_pitr_probe.markers (run_id, marker) VALUES ('$run','before')
RETURNING extract(epoch FROM recorded_at);
SELECT pg_walfile_name(pg_current_wal_lsn());
SQL
)
before_epoch=$(printf '%s\n' "$first" | tail -n 3 | head -n 1)
before_wal=$(printf '%s\n' "$first" | tail -n 1)
[[ $before_epoch =~ ^[0-9]+[.][0-9]+$ ]]
printf 'before_epoch=%s before_wal=%s\n' "$before_epoch" "$before_wal"
# Observe automatic shipping before simulating the incident.
wait_for_wal "$before_wal"
storage sudo stat -c 'before_wal_mtime=%Y' "/var/lib/library-backup/wal/$before_wal"
target=$(primary <<'SQL'
SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"');
SQL
)
sleep 1
second=$(primary <<SQL
INSERT INTO library_pitr_probe.markers (run_id, marker) VALUES ('$run','after');
SELECT extract(epoch FROM clock_timestamp()), pg_walfile_name(pg_current_wal_lsn());
SELECT pg_switch_wal();
SQL
)
incident=$(printf '%s\n' "$second" | tail -n 2 | head -n 1)
IFS='|' read -r incident_epoch after_wal <<< "$incident"
[[ $incident_epoch =~ ^[0-9]+[.][0-9]+$ ]]
rpo=$(awk -v incident="$incident_epoch" -v before="$before_epoch" 'BEGIN { printf "%.6f", incident - before }')
printf 'target_utc=%s incident_epoch=%s after_wal=%s rpo_seconds=%s\n' "$target" "$incident_epoch" "$after_wal" "$rpo"
wait_for_wal "$after_wal"
storage sudo /usr/local/lib/library-backup/restore-pitr.sh "$backup" "$target" "$timeline" "$run"
primary <<SQL
SELECT marker FROM library_pitr_probe.markers WHERE run_id = '$run' ORDER BY marker;
SELECT client_addr, state, pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes
FROM pg_stat_replication;
SQL
awk -v rpo="$rpo" 'BEGIN { exit !(rpo >= 0 && rpo <= 900) }'
