-- Migration 0013: one row per delivered request with the model's real token counts (F2).
-- F3 sums total_tokens per key over a time range for the 5-hour burst and weekly windows,
-- so the hot index is (key_id, at_ms). Times are UTC epoch milliseconds; the Asia/Bangkok
-- week (Wednesday 15:00) is computed in code. Token counts are NULL when the backend did
-- not report them (never guessed here).
CREATE TABLE usage_events (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  at_ms             INTEGER NOT NULL,
  key_id            TEXT,
  owner             TEXT,
  tier              TEXT,
  endpoint          TEXT    NOT NULL DEFAULT 'chat',
  model             TEXT,
  prompt_tokens     INTEGER CHECK (prompt_tokens IS NULL OR prompt_tokens >= 0),
  completion_tokens INTEGER CHECK (completion_tokens IS NULL OR completion_tokens >= 0),
  total_tokens      INTEGER CHECK (total_tokens IS NULL OR total_tokens >= 0),
  requests          INTEGER NOT NULL DEFAULT 1 CHECK (requests >= 0)
);
CREATE INDEX idx_usage_events_key_at   ON usage_events(key_id, at_ms);
CREATE INDEX idx_usage_events_owner_at ON usage_events(owner, at_ms);
