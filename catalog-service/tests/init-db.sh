#!/bin/sh
set -eu
psql --set=ON_ERROR_STOP=1 --username="$POSTGRES_USER" --dbname=postgres \
    --set=catalog_password="$CATALOG_TEST_PASSWORD" --set=replica_password="$CATALOG_TEST_REPLICA_PASSWORD" <<'SQL'
CREATE ROLE catalog LOGIN PASSWORD :'catalog_password';
CREATE DATABASE catalog_db OWNER catalog;
CREATE ROLE catalog_replica REPLICATION LOGIN PASSWORD :'replica_password';
SQL
printf '\n%s\n' 'host replication catalog_replica all scram-sha-256' >> "$PGDATA/pg_hba.conf"
