#!/bin/bash
set -euo pipefail
container=postgres-standby
[[ $(docker exec -u postgres "$container" psql -XAtw -d postgres -c 'SELECT pg_is_in_recovery()') == f ]]
[[ $(docker exec -u postgres "$container" psql -XAtw -d postgres -c 'SELECT count(*) FROM pg_tablespace') == 2 ]]
# Fetch mode keeps the complete backup and required WAL in one tar stream.
exec docker exec -u postgres "$container" pg_basebackup -w -Ft -D - -X fetch -c spread --manifest-checksums=SHA256
