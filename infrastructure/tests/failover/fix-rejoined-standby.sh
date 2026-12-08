#!/bin/bash
set -euo pipefail

OLD=postgres-primary-postgres-1
NEW=postgres-rejoined
VOLUME=postgres_rejoined_data
DIR=/opt/library/postgres-rejoined

STATE=$(sudo docker inspect --format '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' "$OLD")

test "$STATE" = "exited no"

echo "OLD PRIMARY FENCING: PASS"

sudo docker volume inspect "$VOLUME" >/dev/null

sudo test -f /var/lib/docker/volumes/postgres_rejoined_data/_data/standby.signal

echo "STANDBY DATA: FOUND"

sudo docker rm "$NEW"

sudo docker run -d \
    --name "$NEW" \
    --restart=no \
    --network host \
    --user 999:999 \
    -v "$VOLUME:/var/lib/postgresql/data" \
    -v "$DIR/.pgpass:/tmp/.pgpass:ro" \
    postgres:16 \
    postgres \
    -c listen_addresses=localhost,192.168.56.11 \
    -c shared_buffers=64MB \
    -c max_connections=100 \
    -c max_worker_processes=8 \
    -c max_wal_senders=10 \
    -c max_prepared_transactions=0 \
    -c max_locks_per_transaction=64

echo "STANDBY CONTAINER RECREATED"
