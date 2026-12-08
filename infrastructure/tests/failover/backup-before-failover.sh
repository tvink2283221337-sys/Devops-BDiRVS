#!/bin/bash
set -euo pipefail

umask 077

BACKUP_DIR=/opt/library/safety-backups
BACKUP_NAME=pre-failover-$(date -u +%Y%m%d-%H%M%S).sql.gz

sudo install -d -m 700 "$BACKUP_DIR"

sudo docker exec postgres-primary-postgres-1 \
    pg_dumpall -U postgres |
    gzip -c |
    sudo tee "$BACKUP_DIR/$BACKUP_NAME" >/dev/null

sudo chmod 600 "$BACKUP_DIR/$BACKUP_NAME"
sudo gzip -t "$BACKUP_DIR/$BACKUP_NAME"

echo "LOCAL BACKUP: OK"

SSH_KEY=/home/vagrant/.ssh/library_vm3
REMOTE=vagrant@192.168.56.13

ssh -i "$SSH_KEY" "$REMOTE" \
    "sudo install -d -m 700 $BACKUP_DIR"

sudo cat "$BACKUP_DIR/$BACKUP_NAME" |
    ssh -i "$SSH_KEY" "$REMOTE" \
    "sudo sh -c 'umask 077; cat > $BACKUP_DIR/$BACKUP_NAME'"

LOCAL_HASH=$(sudo sha256sum "$BACKUP_DIR/$BACKUP_NAME" | cut -d ' ' -f 1)

REMOTE_HASH=$(ssh -i "$SSH_KEY" "$REMOTE" \
    "sudo sha256sum $BACKUP_DIR/$BACKUP_NAME" | cut -d ' ' -f 1)

test "$LOCAL_HASH" = "$REMOTE_HASH"

ssh -i "$SSH_KEY" "$REMOTE" \
    "sudo gzip -t $BACKUP_DIR/$BACKUP_NAME && sudo ls -lh $BACKUP_DIR/$BACKUP_NAME"

echo "BACKUP TRANSFER: OK"
echo "SHA256 VERIFICATION: PASS"
echo "SAFETY BACKUP COMPLETED SUCCESSFULLY"
