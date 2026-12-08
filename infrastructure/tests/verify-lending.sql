SELECT * FROM outbox_events;

SELECT
    id,
    reader_id,
    book_id,
    copy_id,
    status
FROM reservations
WHERE book_id = 1;

SELECT * FROM title_stock
WHERE book_id = 1;

SELECT
    COUNT(*) AS total_events,
    COUNT(published_at) AS published_events,
    COUNT(*) - COUNT(published_at) AS pending_events
FROM outbox_events;
