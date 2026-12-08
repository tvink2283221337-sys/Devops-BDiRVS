SELECT * FROM processed_events;

SELECT * FROM availability
WHERE book_id = 1;

SELECT
    COUNT(*) AS total_events,
    COUNT(DISTINCT event_id) AS unique_events
FROM processed_events;
