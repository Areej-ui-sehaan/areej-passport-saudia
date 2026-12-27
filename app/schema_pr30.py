"""PR-30 recovery schema (PRD 11, recovery).

Additive only, same pattern as the other schema modules.  The point of this
module is that the durable facts which survive a primary-database loss are
*not* in the database:

* the **receipt journal** is a hash-chained append-only file written outside the
  store (``app/receipts.py``).  A restored database copy can be compared with
  it, but a copy cannot fabricate it.
* ``recovery_receipt_mirror`` is a query convenience only.  It is named a
  mirror so nobody mistakes it for independence: it dies with the database.
* ``recovery_runs`` records each isolated-copy reconciliation — the head
  comparison, the object inventory comparison, the committed stops, the loss
  window, the recovery time and whether reliance may resume.
"""

PR30_SCHEMA = """
-- ---------------------------------------------------------------------------
-- The convenience mirror of the independent receipt journal.  Losing this
-- table is expected in a disaster; the journal file is the evidence.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS recovery_receipt_mirror (
    receipt_ref TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    subject_digest TEXT NOT NULL DEFAULT '',
    object_key TEXT NOT NULL DEFAULT '',
    object_digest TEXT NOT NULL DEFAULT '',
    object_bytes INTEGER,
    audit_seq INTEGER NOT NULL DEFAULT 0,
    committed_at TEXT NOT NULL,
    issued_by_person TEXT NOT NULL,
    issued_by_org TEXT NOT NULL,
    previous_receipt_digest TEXT NOT NULL DEFAULT 'GENESIS',
    receipt_digest TEXT NOT NULL,
    journal_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_receipt_mirror_subject
    ON recovery_receipt_mirror(kind, subject_id);

CREATE TABLE IF NOT EXISTS recovery_runs (
    id TEXT PRIMARY KEY,
    restored_copy_ref TEXT NOT NULL,
    journal_ref TEXT NOT NULL,
    receipts_seen INTEGER NOT NULL DEFAULT 0,
    receipted_head_seq INTEGER NOT NULL DEFAULT 0,
    restored_head_seq INTEGER NOT NULL DEFAULT 0,
    head_gap INTEGER NOT NULL DEFAULT 0,
    lost_commits INTEGER NOT NULL DEFAULT 0,
    loss_window_seconds REAL NOT NULL DEFAULT 0,
    recovery_seconds REAL NOT NULL DEFAULT 0,
    receipts_chain_ok INTEGER NOT NULL DEFAULT 1,
    missing_stops_json TEXT NOT NULL DEFAULT '[]',
    missing_objects_json TEXT NOT NULL DEFAULT '[]',
    digest_mismatches_json TEXT NOT NULL DEFAULT '[]',
    unreceipted_objects_json TEXT NOT NULL DEFAULT '[]',
    verdict TEXT NOT NULL CHECK (verdict IN ('RECONCILED','BLOCKED')),
    reopen_allowed INTEGER NOT NULL DEFAULT 0,
    blocking_reasons_json TEXT NOT NULL DEFAULT '[]',
    report_json TEXT,
    incident_at TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    opened_by_person TEXT NOT NULL,
    opened_by_org TEXT NOT NULL,
    reopened_at TEXT,
    reopened_by_person TEXT,
    reopen_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_recovery_runs_started
    ON recovery_runs(started_at, verdict);
"""

PR30_COLUMNS = {}
