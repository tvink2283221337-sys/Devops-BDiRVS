#!/bin/bash
set -euo pipefail
exec docker exec -u postgres postgres-standby psql -XAtw -d postgres -v ON_ERROR_STOP=1 -c "
SELECT 'library_wal_archive_enabled ' || (current_setting('archive_mode') = 'on' AND NOT pg_is_in_recovery())::int
UNION ALL SELECT 'library_wal_archive_failures_total ' || failed_count FROM pg_stat_archiver
UNION ALL SELECT 'library_wal_archive_pending_files ' || count(*) FROM pg_ls_archive_statusdir() WHERE name LIKE '%.ready';"
