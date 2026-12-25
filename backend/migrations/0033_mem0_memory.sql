-- What the student told the buddy is kept in mem0 (orchestrator/personalization/memory.py, D111).
-- mem0 stores its vectors with pgvector, in the table orchestrator.orchestrator_memory that it creates on first use
-- (id, vector, payload). The extension is created here because the app role may not create extensions.
-- Only when the server has pgvector: a server without it (the old compose image, pgserver in dev tests) still
-- migrates, and memory fails on first use with a clear error instead of every migration after this one failing.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        CREATE EXTENSION IF NOT EXISTS vector;
    END IF;
END $$;
