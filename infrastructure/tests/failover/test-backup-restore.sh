#!/bin/bash
set -euo pipefail
umask 077

NAME="library-restore-test-$(date +%s)"
BACKUP=/opt/library/safety-backups/pre-failover-20261208-022411.sql.gz
SSH_KEY=/home/vagrant/.ssh/library_vm3
LOG=$(mktemp)

cleanup() {
    sudo docker rm -fv "$NAME" >/dev/null 2>&1 || true
    rm -f "$LOG"
}

trap cleanup EXIT

START=$(date +%s)

echo "Starting isolated PostgreSQL"

sudo docker run -d \
    --name "$NAME" \
    --network none \
    --memory 256m \
    -e POSTGRES_USER=postgres \
    -e POSTGRES_DB=postgres \
    -e POSTGRES_HOST_AUTH_METHOD=trust \
    postgres:16 \
    postgres -c shared_buffers=32MB -c max_connections=10

READY=0

for i in $(seq 1 60); do
    if sudo docker exec "$NAME" pg_isready -U postgres -d postgres >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 2
done

test "$READY" = 1

echo "Temporary PostgreSQL: READY"
echo "Restoring backup from VM3"

if ! ssh -i "$SSH_KEY" vagrant@192.168.56.13 \
    "sudo gzip -dc $BACKUP" |
    sed '/^CREATE ROLE postgres;$/d' |
    sudo docker exec -i "$NAME" \
    psql -X -q -U postgres -d postgres -v ON_ERROR_STOP=1 >"$LOG" 2>&1
then
    echo "RESTORE FAILED"
    grep -E "ERROR:|FATAL:" "$LOG" | cut -c1-250 || true
    exit 1
fi

echo "RESTORE: PASS"

sudo docker exec "$NAME" \
    psql -U postgres -d postgres -c '\l'

sudo docker exec "$NAME" \
    psql -U postgres -d lending_db \
    -c 'SELECT COUNT(*) AS reservations FROM reservations;' \
    -c 'SELECT COUNT(*) AS copies FROM copies;' \
    -c 'SELECT COUNT(*) AS events FROM outbox_events;'

sudo docker exec "$NAME" \
    psql -U postgres -d catalog_db \
    -c 'SELECT book_id, total, available, version FROM availability;'

sudo docker exec "$NAME" \
    psql -U postgres -d users_db \
    -c 'SELECT COUNT(*) AS users FROM users;'

END=$(date +%s)

echo "RESTORE TIME: $((END-START)) seconds"
echo "RESTORE TEST COMPLETED"
