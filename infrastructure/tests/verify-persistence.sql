SELECT COUNT(*) AS reservations FROM reservations;
SELECT COUNT(*) AS copies FROM copies;
SELECT COUNT(*) AS events FROM outbox_events;

SELECT id, book_id, reader_id, status
FROM reservations
ORDER BY id;
