#!/bin/bash
set -euo pipefail
shopt -s nullglob
spool=/opt/library/postgres-standby/data/pg_wal/library-archive
for file in "$spool"/*.ready; do
    name=${file##*/}
    name=${name%.ready}
    checksum=$(sha256sum "$file")
    timeout 25 ssh -F /etc/library-backup/ssh_config archive-vm3 "put $name ${checksum%% *}" < "$file"
    mv -T -- "$file" "$spool/$name.ack"
done
