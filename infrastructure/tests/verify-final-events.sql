SELECT book_id, total, available, version, as_of
FROM availability
WHERE book_id IN (1, 2)
ORDER BY book_id;

SELECT
    COUNT(*) AS total_events,
    COUNT(DISTINCT event_id) AS unique_events
FROM processed_events;
