-- Migration 0015: Google accounts on the hub (F5b PR 1).
-- An account is an org_users row created by Google sign-in. It signs in to the hub with a
-- session token (only sha256 stored) and creates its own Access Keys, labelled by purpose.

-- web | terminal | agent for keys made from the hub; NULL for keys an admin issued.
ALTER TABLE org_api_keys ADD COLUMN label TEXT;
ALTER TABLE org_api_keys ADD COLUMN purpose TEXT
  CHECK (purpose IS NULL OR purpose IN ('web','terminal','agent'));

-- Hub sessions of Google accounts: Authorization: Bearer lca_s_... on /api/account/*.
CREATE TABLE account_sessions (
  token_hash TEXT PRIMARY KEY,
  username   TEXT    NOT NULL,
  created_ms INTEGER NOT NULL,
  expires_ms INTEGER NOT NULL
);
CREATE INDEX idx_account_sess_user ON account_sessions(username);
CREATE INDEX idx_account_sess_exp  ON account_sessions(expires_ms);
