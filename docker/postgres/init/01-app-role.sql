-- Runs once, when the local database volume is first created.
-- "mizan" owns the tables and runs migrations. "mizan_app" is what the app connects as; it
-- gets only the rights each migration grants (so it can never alter append-only history).
CREATE ROLE mizan_app LOGIN PASSWORD 'mizan_app';
