"""PR-44 schema: G3's signed-history record.

G3's required record is "A19 with a verified native document, a deliberately
incomplete evidence package and a proof history that survives withdrawal".  Each
of those already has a home in the domain — signed artefacts (PR-38), export
packages (PR-25/38), decision withdrawals (PR-01/§14) — so this row needs one
table only: the versioned record that cites them.

Every item keeps its executed detail beside its verdict, because the point of the
record is what the checks *saw*: which package verified, which tampered copy was
caught and with which code, which decision was withdrawn and where the archive
still carries it.
"""

SIGNED_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS signed_history_records (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  items_json TEXT NOT NULL,
  failing_items_json TEXT NOT NULL,
  not_run_json TEXT NOT NULL,
  package_id TEXT,
  withdrawal_id TEXT,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signed_history_records_project
  ON signed_history_records(project_id, version);
"""
