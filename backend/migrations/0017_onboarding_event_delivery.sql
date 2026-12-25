-- 0017: delivery bookkeeping for onboarding.event (decision D36). Additive only.
--
-- The orchestrator's consumer claims undelivered rows (FOR UPDATE SKIP LOCKED, so two workers never deliver the same
-- row), publishes each on its bus and sets delivered_at. A failed delivery counts an attempt and keeps the error; a
-- row past the configured attempt limit stays undelivered and visible, it is never dropped.

ALTER TABLE onboarding.event ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
ALTER TABLE onboarding.event ADD COLUMN IF NOT EXISTS last_error text;
CREATE INDEX IF NOT EXISTS onboarding_event_pending ON onboarding.event (event_id) WHERE delivered_at IS NULL;
