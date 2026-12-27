"""PR-40 schema: official-channel references for the field surface.

One table: the channels a person may actually use, with the reference and the
issuer that make the channel official.  It is deliberately separate from the
decision record — a channel is where an act happens, never a substitute for it.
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

PR40_COLUMNS: dict = {}
