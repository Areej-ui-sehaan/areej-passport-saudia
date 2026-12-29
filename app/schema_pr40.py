"""PR-40 schema: official channels, and the offline bundle a device may keep.

``field_channels`` is where an act happens — the reference and issuer that make a
channel official — and it is separate from the decision record on purpose.

``field_offline_bundles`` is what a phone may cache before it loses signal.  It is
a table rather than a client convention because A21 is a statement about *what may
still be on the screen after the connection drops*: the bundle records what was
issued, in which languages, as of when, and — the part that matters — it holds no
permission data at all.  A device cannot show an indicator offline because there
is none to show, and the record of what was issued is checkable afterwards.
"""
from __future__ import annotations

PR40_SCHEMA = """
CREATE TABLE IF NOT EXISTS field_channels (
    id TEXT PRIMARY KEY,
    purpose TEXT NOT NULL
        CHECK (purpose IN ('decision','notification','grievance','records')),
    channel TEXT NOT NULL,
    reference TEXT NOT NULL,
    issued_by_org TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE (purpose, channel)
);
CREATE INDEX IF NOT EXISTS idx_field_channels_purpose
    ON field_channels(purpose, channel);
"""

PR40_COLUMNS = {
    "field_channels": {
        # What the channel is for, in the reader's words, and when it was last
        # confirmed usable.  A stale reference is worse than none.
        "label_json": "TEXT NOT NULL DEFAULT '{}'",
        "checked_at": "TEXT",
    },
}

PR40_SCHEMA += """
CREATE TABLE IF NOT EXISTS field_offline_bundles (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id),
    batch_ids_json TEXT NOT NULL DEFAULT '[]',
    organisation_id TEXT NOT NULL,
    issued_by_person TEXT NOT NULL,
    locales_json TEXT NOT NULL DEFAULT '[]',
    as_of TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    digest TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_field_offline_bundles_org
    ON field_offline_bundles(organisation_id, created_at);
"""
