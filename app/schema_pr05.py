"""PR-05 / Case relations for app.db.SCHEMA.

Kept beside the schema so app/db.py stays focused on the store/journal;
CREATE TABLE IF NOT EXISTS makes this safe for existing databases.
"""

PR05_SCHEMA = """
-- ---------------------------------------------------------------------------
-- PR-5 iteration (PR-05 / Case audit): prior-lineage links between a batch
-- and the related batch that supersedes its physical description, and the
-- logged basis for treating two similar cases as distinct (duplicate
-- detection never merges physical records automatically).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS batch_lineage_links (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    prior_batch_id TEXT NOT NULL REFERENCES batches(id),
    relation TEXT NOT NULL DEFAULT 'material_change'
        CHECK (relation IN ('material_change','replacement','continuation')),
    reason TEXT NOT NULL DEFAULT '',
    created_by_person TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(batch_id, prior_batch_id, relation)
);

CREATE TABLE IF NOT EXISTS batch_distinctness_reviews (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    other_batch_id TEXT NOT NULL REFERENCES batches(id),
    basis TEXT NOT NULL,
    reviewed_by_person TEXT NOT NULL,
    reviewed_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL
);

"""
