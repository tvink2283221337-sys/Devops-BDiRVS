#!/bin/sh
set -eu
if [ ! -s "$PGDATA/PG_VERSION" ]; then
    install -d -o postgres -g postgres -m 0700 "$PGDATA"
    gosu postgres pg_basebackup -h postgres -U catalog_replica -D "$PGDATA" -R -Xs
fi
exec gosu postgres postgres
