#!/bin/bash
set -euo pipefail
umask 077
source_path=$1
name=$2
[[ $name =~ ^([0-9A-F]{24}([.][0-9A-F]{8}[.]backup)?|[0-9A-F]{8}[.]history)$ ]]
spool="$PGDATA/pg_wal/library-archive"
if [[ ! -f "$spool/$name.ack" && ! -f "$spool/$name.ready" ]]; then
    cp -- "$source_path" "$spool/$name.tmp"
    mv -T -- "$spool/$name.tmp" "$spool/$name.ready"
fi
for ((attempt=0; attempt<30; attempt++)); do
    if [[ -f "$spool/$name.ack" ]]; then
        rm -- "$spool/$name.ack"
        exit 0
    fi
    sleep 1
done
echo "WAL $name: VM3 has not acknowledged durable storage" >&2
exit 1
