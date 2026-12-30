"""PR-60 schema: the closed-loop flush probe (Delivery Plan §02).

A probe is an exercise, not a case: it belongs to a project, it happens before any case
exists, and it records five *references* per flush record rather than the records
themselves. There is deliberately no column for document content, an upload, a file or a
person's name — §02 asks for "a redacted link", and a table cannot store what it has no
column for.
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS flush_probes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    -- which records were asked for, and the date the "last three" is relative to.
    selection_basis TEXT NOT NULL,
    selection_on TEXT NOT NULL,
    -- who was asked: a redacted reference to the commissioning lead, never a name.
    commissioning_lead_ref TEXT NOT NULL DEFAULT '',
    asked_at TEXT NOT NULL,
    records_requested INTEGER NOT NULL DEFAULT 3,
    state TEXT NOT NULL DEFAULT 'OPEN' CHECK (state IN ('OPEN','CLOSED')),
    closed_at TEXT,
    closed_by TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flush_probe_records (
    id TEXT PRIMARY KEY,
    probe_id TEXT NOT NULL REFERENCES flush_probes(id),
    label TEXT NOT NULL,
    occurred_on TEXT NOT NULL,
    -- self-reported retrieval time: the §02 test is "in minutes".
    minutes_spent INTEGER,
    -- the five links: a reference and a state each.  The quantity link carries the
    -- volume it found, in a stated unit, because a bare number is not an answer.
    physical_system_ref TEXT NOT NULL DEFAULT '',
    route_ref TEXT NOT NULL DEFAULT '',
    basis_ref TEXT NOT NULL DEFAULT '',
    accepting_party_ref TEXT NOT NULL DEFAULT '',
    quantity_ref TEXT NOT NULL DEFAULT '',
    physical_system_state TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED',
    route_state TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED',
    basis_state TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED',
    accepting_party_state TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED',
    quantity_state TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED',
    -- when the basis names an instrument this product holds, the probe checks it against
    -- the flush date and reports the mismatch rather than editing the claim.
    basis_instrument_id TEXT REFERENCES instruments(id),
    quantity_raw TEXT NOT NULL DEFAULT '',
    quantity_unit TEXT NOT NULL DEFAULT '',
    quantity_litres TEXT,
    supplied_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_flush_probes_project
    ON flush_probes(project_id, state);
CREATE INDEX IF NOT EXISTS idx_flush_probe_records_probe
    ON flush_probe_records(probe_id, occurred_on);
"""
