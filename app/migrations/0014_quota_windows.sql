-- Migration 0014: Hybrid Dual-Window Quota (F3).
-- Usage per window is summed from usage_events (charged_tokens, else total_tokens) plus open
-- reservations, so there is no counter to reset: a new window simply starts summing from its
-- own start. Times are UTC epoch milliseconds; Asia/Bangkok boundaries are computed in code.
ALTER TABLE usage_events ADD COLUMN charged_tokens INTEGER
  CHECK (charged_tokens IS NULL OR charged_tokens >= 0);

-- 5-hour burst window, anchored at the key's first request after the previous window ended.
CREATE TABLE quota_burst (
  key_id   TEXT PRIMARY KEY,
  start_ms INTEGER NOT NULL
);

-- Tokens held for a chat between admission and settle (estimate = prompt + max_tokens).
-- Settle or release deletes the row; rows older than the reservation TTL are ignored.
CREATE TABLE quota_reservations (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  key_id TEXT    NOT NULL,
  at_ms  INTEGER NOT NULL,
  tokens INTEGER NOT NULL CHECK (tokens >= 0),
  daily  INTEGER NOT NULL DEFAULT 0 CHECK (daily IN (0,1))
);
CREATE INDEX idx_quota_res_key_at ON quota_reservations(key_id, at_ms);

-- Closed weekly windows (Wednesday 15:00 Asia/Bangkok), written by scripts/quota_rollover.py.
CREATE TABLE quota_weeks (
  key_id        TEXT    NOT NULL,
  week_start_ms INTEGER NOT NULL,
  tokens        INTEGER NOT NULL,
  requests      INTEGER NOT NULL,
  closed_at_ms  INTEGER NOT NULL,
  PRIMARY KEY (key_id, week_start_ms)
);
