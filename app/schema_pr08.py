"""PR-08 lineage relations for app.db.SCHEMA (ADR 13).

Kept beside the schema so app/db.py stays focused on the store/journal;
CREATE TABLE IF NOT EXISTS makes this safe for existing databases.
"""

PR08_SCHEMA = """
-- ---------------------------------------------------------------------------
-- PR-8 iteration (PR-08 / Lineage audit): explicit merge links between
-- batches.  A merged batch merges away exactly once and closes; openings
-- and histories of both batches are never rewritten.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS batch_merges (
    id TEXT PRIMARY KEY,
    surviving_batch_id TEXT NOT NULL REFERENCES batches(id),
    merged_batch_id TEXT NOT NULL REFERENCES batches(id),
    reason TEXT NOT NULL DEFAULT '',
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(merged_batch_id)
);

"""
