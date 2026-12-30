"""PR-59 schema: published records as discovery leads (Delivery Plan §02).

Two tables and no more.  A lead is a citation of a published document plus the claim it
supports *and* the claim it does not; a contradiction is a row naming two documents that
disagree, because preserving both is the point and resolving them automatically would be
a decision nobody made.  There is deliberately no column for "verified lead", "grade",
"customer" or "violator": the first two would be a judgement this record cannot carry,
and the last two would be the finding §02 forbids.
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_leads (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    -- the citation: who published it, what it is called, which item, which reference,
    -- where the copy came from, when, and on what page.  A lead without a citation is
    -- an anecdote, so every one of these is part of the record.
    publisher TEXT NOT NULL,
    title TEXT NOT NULL,
    item_ref TEXT NOT NULL DEFAULT '',
    document_ref TEXT NOT NULL DEFAULT '',
    retrieved_from TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    page_ref TEXT NOT NULL DEFAULT '',
    -- the bounded claim: what it establishes, and what it does not.  The second is
    -- required at the API, because a published minute's value is what it fails to prove.
    establishes TEXT NOT NULL,
    does_not_establish TEXT NOT NULL,
    -- what the lead is about: the instrument must match these before it can be promoted.
    parcel_ref TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL DEFAULT '',
    point_ref TEXT NOT NULL DEFAULT '',
    stream_category TEXT NOT NULL DEFAULT '',
    project_stage TEXT NOT NULL DEFAULT 'UNSTATED',
    -- a validity the document states on its face, if any.  Committee minutes state
    -- none, and "none" is preserved as none rather than filled with a guess.
    published_valid_from TEXT,
    published_valid_to TEXT,
    -- LEAD until the operative document is supplied; there is no third state.
    status TEXT NOT NULL DEFAULT 'LEAD'
        CHECK (status IN ('LEAD','OPERATIVE_SUPPLIED')),
    instrument_id TEXT REFERENCES instruments(id),
    evidence_id TEXT REFERENCES evidence_files(id),
    promoted_by TEXT,
    promoted_at TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_contradictions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    subject TEXT NOT NULL,
    lead_id TEXT NOT NULL REFERENCES discovery_leads(id),
    other_ref TEXT NOT NULL,
    detail TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (state IN ('OPEN','RESOLVED_BY_LATER_DOCUMENT')),
    resolved_by_ref TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    resolved_by TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_project ON discovery_leads(project_id, status);
CREATE INDEX IF NOT EXISTS idx_lead_contradictions_project
    ON lead_contradictions(project_id, state);
"""
