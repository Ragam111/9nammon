-- F5b PR 2: prepaid credit for Google accounts.
-- Balance in satang (integer, never floats). The ledger is append-only: every change to a
-- balance is one row, and idempotency_key makes a retried top-up or charge a no-op.
CREATE TABLE wallets (
  username       TEXT    PRIMARY KEY,
  balance_satang INTEGER NOT NULL DEFAULT 0,
  updated_ms     INTEGER NOT NULL
);

CREATE TABLE ledger (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  username        TEXT    NOT NULL,
  delta_satang    INTEGER NOT NULL,
  reason          TEXT    NOT NULL CHECK (reason IN ('topup','chat','refund','adjust')),
  ref             TEXT,
  key_id          TEXT,
  tokens          INTEGER,
  idempotency_key TEXT    NOT NULL UNIQUE,
  created_ms      INTEGER NOT NULL
);
CREATE INDEX idx_ledger_user_at ON ledger(username, created_ms);
CREATE INDEX idx_ledger_key_at ON ledger(key_id, created_ms);

-- Credit held for a chat between admission and settle; released with the reservation.
ALTER TABLE quota_reservations ADD COLUMN credit_owner TEXT;
ALTER TABLE quota_reservations ADD COLUMN credit_satang INTEGER NOT NULL DEFAULT 0;
