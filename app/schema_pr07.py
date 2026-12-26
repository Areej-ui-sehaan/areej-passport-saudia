"""PR-07 declaration relations for app.db.SCHEMA (ADR 12).

Kept beside the schema so app/db.py stays focused on the store/journal;
CREATE TABLE IF NOT EXISTS makes this safe for existing databases.
"""

PR07_SCHEMA = """
-- ---------------------------------------------------------------------------
-- PR-7 iteration (PR-07 / Declaration audit): the revision-level
-- completeness assertion.  An empty declaration list is complete only with
-- an explicit declaration of none; entries contradict a none assertion.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS batch_declaration_assertions (
    revision_id TEXT PRIMARY KEY REFERENCES batch_revisions(id),
    assertion TEXT NOT NULL CHECK (assertion IN ('none','complete')),
    basis TEXT NOT NULL DEFAULT '',
    asserted_by_person TEXT NOT NULL,
    asserted_by_org TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

"""
