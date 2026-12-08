BEGIN;

UPDATE reservations
SET expires_at = NOW() - INTERVAL '1 minute'
WHERE id IN (1, 3)
  AND book_id IN (1, 2)
  AND status = 'ready'
RETURNING id, book_id, status, expires_at;

COMMIT;
