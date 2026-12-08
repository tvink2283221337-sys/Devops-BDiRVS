#!/bin/bash
set -euo pipefail
case "${SSH_ORIGINAL_COMMAND:-}" in
    backup)
        exec sudo -n /usr/local/lib/library-backup/stream-base.sh
        ;;
    metrics)
        exec sudo -n /usr/local/lib/library-backup/wal-status.sh
        ;;
    *)
        exit 1
        ;;
esac
