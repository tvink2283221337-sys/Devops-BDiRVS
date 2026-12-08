#!/bin/bash
set -euo pipefail
umask 077

OLD=postgres-primary-postgres-1
NEW=postgres-rejoined
VOLUME=postgres_rejoined_data
DIR=/opt/library/postgres-rejoined

STATE=$(sudo docker inspect --format '{{.State.Status}} {{.HostConfig.RestartPolicy.Name}}' "$OLD")

test "$STATE" = "exited no"

if sudo docker volume inspect "$VOLUME" >/dev/null 2>&1; then
    echo "New volume already exists. Manual verification required."
    exit 1
fi

if sudo docker container inspect "$NEW" >/dev/null 2>&1; then
    echo "New container already exists. Manual verification required."
    exit 1
fi

echo "OLD PRIMARY FENCING: PASS"

sudo install -d -m 700 "$DIR"

PASSWORD=$(sudo cat /opt/library/postgres-primary/.replication-password)

printf '192.168.56.12:5432:replication:library_replicator:%s\n' "$PASSWORD" |
    sudo tee "$DIR/.pgpass" >/dev/null

unset PASSWORD

sudo chown 999:999 "$DIR/.pgpass"
sudo chmod 600 "$DIR/.pgpass"

sudo docker volume create "$VOLUME"

sudo docker run --rm --network none \
    --user root \
    -v "$VOLUME:/var/lib/postgresql/data" \
    postgres:16 \
    sh -c 'chown 999:999 /var/lib/postgresql/data && chmod 700 /var/lib/postgresql/data'

echo "Starting reverse base backup"

sudo docker run --rm \
    --network host \
    --user 999:999 \
    -v "$VOLUME:/var/lib/postgresql/data" \
    -v "$DIR/.pgpass:/tmp/.pgpass:ro" \
    postgres:16 \
    pg_basebackup \
    -d "host=192.168.56.12 port=5432 user=library_replicator passfile=/tmp/.pgpass application_name=library_vm1_standby" \
    -D /var/lib/postgresql/data \
    -Fp -Xs -P -R -w

echo "REVERSE BASE BACKUP: PASS"

sudo docker run -d \
    --name "$NEW" \
    --restart unless-stopped \
    --network host \
    --user 999:999 \
    -v "$VOLUME:/var/lib/postgresql/data" \
    -v "$DIR/.pgpass:/tmp/.pgpass:ro" \
    postgres:16 \
    postgres \
    -c listen_addresses=localhost,192.168.56.11 \
    -c shared_buffers=64MB \
    -c max_connections=100

echo "NEW STANDBY STARTED"
