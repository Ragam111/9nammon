-- 0017: monthly packages per Google account (free 20M / paid 50M / max 1000M tokens a month)
-- and the one-time sign-up bonus. One row per account; it is never deleted, so closing and
-- reopening an account (same Google email) never grants the bonus twice.
CREATE TABLE account_plans (
  username TEXT PRIMARY KEY,
  tier TEXT NOT NULL DEFAULT 'free' CHECK (tier IN ('free', 'paid', 'max')),
  bonus_tokens INTEGER NOT NULL DEFAULT 0 CHECK (bonus_tokens >= 0),
  bonus_used INTEGER NOT NULL DEFAULT 0 CHECK (bonus_used >= 0),
  updated_ms INTEGER NOT NULL
);
ALTER TABLE usage_events ADD COLUMN bonus_tokens INTEGER NOT NULL DEFAULT 0;
