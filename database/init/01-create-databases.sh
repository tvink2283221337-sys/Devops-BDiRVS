#!/usr/bin/env bash
set -Eeuo pipefail

# Runs only when the PostgreSQL data volume is initialized for the first time.
# The database schema/tables are NOT created here; each service runs its own
# Alembic migrations, as required by DATABASE.md.

required=(USERS_DB_USER USERS_DB_PASSWORD CATALOG_DB_USER CATALOG_DB_PASSWORD LENDING_DB_USER LENDING_DB_PASSWORD)
for key in "${required[@]}"; do
  if [[ -z "${!key:-}" ]]; then
    echo "Missing required database initialization variable: $key" >&2
    exit 1
  fi
done

# Service roles must be distinct from each other and from the bootstrap admin.
for role in "$USERS_DB_USER" "$CATALOG_DB_USER" "$LENDING_DB_USER"; do
  if [[ "$role" == "$POSTGRES_USER" ]]; then
    echo "Service DB role must not be the PostgreSQL bootstrap admin" >&2
    exit 1
  fi
done
if [[ "$USERS_DB_USER" == "$CATALOG_DB_USER" || "$USERS_DB_USER" == "$LENDING_DB_USER" || "$CATALOG_DB_USER" == "$LENDING_DB_USER" ]]; then
  echo "Each service must use a separate PostgreSQL login" >&2
  exit 1
fi

psql --username "$POSTGRES_USER" --dbname postgres -v ON_ERROR_STOP=1 \
  -v users_role="$USERS_DB_USER" -v users_password="$USERS_DB_PASSWORD" \
  -v catalog_role="$CATALOG_DB_USER" -v catalog_password="$CATALOG_DB_PASSWORD" \
  -v lending_role="$LENDING_DB_USER" -v lending_password="$LENDING_DB_PASSWORD" <<'SQL'
-- psql's format() safely quotes role names and password literals.
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'users_role', :'users_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'users_role') \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'catalog_role', :'catalog_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'catalog_role') \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'lending_role', :'lending_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'lending_role') \gexec

SELECT format('CREATE DATABASE users_db OWNER %I', :'users_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'users_db') \gexec
SELECT format('CREATE DATABASE catalog_db OWNER %I', :'catalog_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'catalog_db') \gexec
SELECT format('CREATE DATABASE lending_db OWNER %I', :'lending_role')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'lending_db') \gexec

-- By default PUBLIC can connect to every DB. Restrict cross-service access.
REVOKE CONNECT ON DATABASE users_db FROM PUBLIC;
REVOKE CONNECT ON DATABASE catalog_db FROM PUBLIC;
REVOKE CONNECT ON DATABASE lending_db FROM PUBLIC;
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
SQL
