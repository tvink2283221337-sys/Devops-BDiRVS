#!/bin/bash
set -euo pipefail

RULE="host replication library_replicator 192.168.56.11/32 scram-sha-256"

if ! sudo docker exec postgres-standby grep -Fxq "$RULE" /var/lib/postgresql/data/pg_hba.conf; then
    printf '%s\n' "$RULE" |
        sudo docker exec -i -u postgres postgres-standby \
        sh -c 'cat >> /var/lib/postgresql/data/pg_hba.conf'
fi

sudo docker exec postgres-standby psql -U postgres -d postgres \
    -v ON_ERROR_STOP=1 \
    -c 'SELECT pg_reload_conf();'

sudo docker exec postgres-standby psql -U postgres -d postgres \
    -c 'TABLE pg_hba_file_rules;'

echo "REVERSE REPLICATION ACCESS CONFIGURED"
