-- Use the owner role in the dedicated test schema for this example.
-- The statement is idempotent.
CREATE TABLE IF NOT EXISTS RELEASE_CHECK_ITEMS (ITEM_ID, LABEL) AS
SELECT column1::INTEGER, column2::VARCHAR
FROM VALUES (1, 'synthetic-item'), (2, NULL);
