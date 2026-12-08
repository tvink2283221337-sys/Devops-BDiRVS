SELECT
    id,
    reader_id,
    book_id,
    copy_id,
    status,
    expires_at
FROM reservations
WHERE book_id IN (1, 2)
ORDER BY id;

SELECT book_id, total, available, version
FROM title_stock
WHERE book_id IN (1, 2)
ORDER BY book_id;

SELECT book_id, event_type, version, attempts, published_at
FROM outbox_events
ORDER BY book_id, version, event_type;

SELECT
    COUNT(*) AS total_events,
    COUNT(published_at) AS published_events,
    COUNT(*) - COUNT(published_at) AS pending_events
FROM outbox_events;
