"""PR-45 schema: G4's shadow-observation record.

G4's required record is "A20–A21, contact drill, applicable notification clocks,
language comprehension, availability fallback and unresolved issues register".
Six of the seven already have a home in the domain — incident clocks and retention
(PR-39), the offline receipt and the locale catalogue (PR-40), the staffed roster
and tested fallbacks (PR-32), and the follow-up windows (PR-22) — so, like G3, G4
needs one table: the versioned record that cites them and keeps, per item, what
the observation saw.

The unresolved-issues register is the exception: it is *composed* here from the
open follow-up windows, the open operations incidents and the unresolved
reliability defects, and it is stored with each entry's owner and review point,
because a register that exists only in a report is the thing this row is meant to
prevent.
"""

SHADOW_OBSERVATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_observation_records (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  batch_id TEXT,
  version INTEGER NOT NULL,
  supersedes_id TEXT,
  superseded_by TEXT,
  items_json TEXT NOT NULL,
  failing_items_json TEXT NOT NULL,
  nothing_checked_json TEXT NOT NULL,
  register_json TEXT NOT NULL,
  complete INTEGER NOT NULL,
  recorded_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shadow_observation_records_project
  ON shadow_observation_records(project_id, version);
"""
